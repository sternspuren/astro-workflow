# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hintergrund-Warteschlange: Rohdaten aufs NAS legen bzw. in den Arbeitsvorrat holen,
während in der App weitergearbeitet wird.

Aufgaben (dict):
  op "up"    src → dst_dir (Rohdaten); danach src entfernen, falls remove
  op "down"  src (liegt schon in den Rohdaten) → local_dir (Arbeitsvorrat)
  op "both"  src → local_dir, dann src → dst_dir (wie "up")

Die Warteschlange wird als JSON gespeichert und nach einem Neustart fortgesetzt.
Originale werden erst entfernt, wenn die Kopie geprüft in den Rohdaten liegt.
"""
from __future__ import annotations

from i18n import _
import plat

import collections
import hashlib
import json
import os
import shutil
import threading
import time
import uuid

from PySide6.QtCore import QObject, QThread, QTimer, Signal

import ingest
import nas
from workers import file_hash, human_size, remove_file

STATE_DIR = plat.state_dir()
STATE_FILE = os.path.join(STATE_DIR, "warteschlange.json")


# ---------------------------------------------------------------------------------
# Datei-Operationen (laufen im Hintergrund-Thread)
# ---------------------------------------------------------------------------------
def copy_verified(src: str, dst: str, src_hash: str | None = None) -> str:
    """Kopiert src nach dst (über .part), liest die Quelle nur einmal und prüft die Kopie.
    Gibt den Hash der Quelle zurück; wirft IOError bei Abweichung."""
    part = dst + ".part"
    hs = hashlib.blake2b(digest_size=32)
    with open(src, "rb") as fi, open(part, "wb") as fo:
        while True:
            block = fi.read(4 * 1024 * 1024)
            if not block:
                break
            hs.update(block)
            fo.write(block)
    shutil.copystat(src, part)
    h_src = hs.hexdigest()
    if src_hash and src_hash != h_src:
        os.remove(part)
        raise IOError(_("Quelle hat sich während des Kopierens verändert"))
    if file_hash(part) != h_src:
        os.remove(part)
        raise IOError(_("Kopie weicht vom Original ab"))
    os.replace(part, dst)
    return h_src


def to_local(src: str, local_dir: str) -> str:
    """Kopie in den Arbeitsvorrat; 'ok' oder 'already'."""
    os.makedirs(local_dir, exist_ok=True)
    ldst = os.path.join(local_dir, os.path.basename(src))
    if os.path.exists(ldst) and os.path.getsize(ldst) == os.path.getsize(src):
        return "already"
    copy_verified(src, ldst)
    return "ok"


def to_rohdaten(src: str, dst_dir: str, remove: bool) -> str:
    """Ablage in den Rohdaten; 'ok', 'already' oder 'conflict'. Fehler → Exception."""
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.join(dst_dir, os.path.basename(src))
    if os.path.exists(dst):
        if os.path.getsize(dst) == os.path.getsize(src) and file_hash(dst) == file_hash(src):
            if remove:
                os.remove(src)
            return "already"
        return "conflict"
    if remove and ingest.same_device(src, dst_dir):
        os.rename(src, dst)
    else:
        copy_verified(src, dst)
        if remove:
            os.remove(src)
    return "ok"


def run_task(t: dict) -> str:
    op = t["op"]
    if op == "down":
        return to_local(t["src"], t["local_dir"])
    if op == "both" and t.get("local_dir"):
        try:
            to_local(t["src"], t["local_dir"])
        except Exception:
            pass                                    # Rohdaten sind wichtiger – Fehler zählt unten nicht
    return to_rohdaten(t["src"], t["dst_dir"], t.get("remove", False))


# ---------------------------------------------------------------------------------
class _Worker(QObject):
    progress = Signal(str, int, str, str, int)      # batch, index, status, name, bytes
    paused = Signal(str)                            # Grund
    finished = Signal()
    log = Signal(str)

    def __init__(self, queue: "collections.deque", lock: threading.Lock, root: str):
        super().__init__()
        self.q = queue
        self.lock = lock
        self.root = root
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        while not self._stop:
            with self.lock:
                if not self.q:
                    break
                item = self.q.popleft()
            bid, idx, t = item
            name = os.path.basename(t["src"])
            try:
                size = os.path.getsize(t["src"])
            except OSError:
                size = 0
            try:
                status = run_task(t)
            except FileNotFoundError as e:
                # Quelle weg: schon erledigt (z. B. nach Absturz) oder wirklich verloren
                dst = os.path.join(t.get("dst_dir") or "", name)
                if t["op"] != "down" and os.path.exists(dst):
                    status = "already"
                else:
                    status = "error"
                    self.log.emit(_("Hintergrund: {0} – {1}").format(name, e))
            except Exception as e:
                if self.root and nas.probe(self.root, timeout=4.0, use_cache=False) != nas.OK:
                    with self.lock:
                        self.q.appendleft(item)     # später erneut
                    self.paused.emit(_("rohdaten nicht erreichbar"))
                    break
                status = "error"
                self.log.emit(_("Hintergrund: FEHLER bei {0}: {1}").format(name, e))
            if status == "conflict":
                self.log.emit(_("Hintergrund: KONFLIKT – andere Datei gleichen Namens in den Rohdaten, Original bleibt: {0}").format(name))
            self.progress.emit(bid, idx, status, name, size)
        self.finished.emit()


class BackgroundQueue(QObject):
    """Verwaltet die Warteschlange im Hauptthread."""
    changed = Signal()
    batch_done = Signal(dict)

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.batches: dict[str, dict] = {}
        self.q = collections.deque()
        self.lock = threading.Lock()
        self.thread = None
        self.worker = None
        self.paused_reason = ""
        self._dirty = 0
        self._rate = []                              # (zeit, bytes) für die Restzeit
        self.retry = QTimer(self)
        self.retry.setInterval(60_000)
        self.retry.timeout.connect(self.start)

    # ---- Zustand -----------------------------------------------------------------
    def pending(self) -> int:
        return sum(b["total"] - b["done"] for b in self.batches.values())

    def pending_bytes(self) -> int:
        return sum(t.get("size", 0) for b in self.batches.values() for i, t in enumerate(b["tasks"])
                   if i not in b["finished"])

    def pending_by_dir(self) -> tuple[int, int]:
        """(offen Richtung Rohdaten, offen Richtung Arbeitsvorrat)"""
        up = down = 0
        for bt in self.batches.values():
            for i, t in enumerate(bt["tasks"]):
                if i in bt["finished"]:
                    continue
                if t["op"] in ("up", "both"):
                    up += 1
                if t["op"] in ("down", "both") and t.get("local_dir"):
                    down += 1
        return up, down

    def pending_for_local(self, local_dir: str) -> int:
        n = 0
        for b in self.batches.values():
            for i, t in enumerate(b["tasks"]):
                if i not in b["finished"] and t.get("local_dir") == local_dir and t["op"] in ("down", "both"):
                    n += 1
        return n

    def failures(self) -> list[tuple[str, int]]:
        return [(bid, i) for bid, b in self.batches.items() for i, s in b["status"].items()
                if s in ("error", "conflict")]

    def active(self) -> bool:
        return self.pending() > 0

    def eta_text(self) -> str:
        now = time.time()
        self._rate = [(t, b) for t, b in self._rate if now - t < 60]
        if len(self._rate) < 2:
            return ""
        span = now - self._rate[0][0]
        done = sum(b for _x, b in self._rate)
        if span <= 0 or done <= 0:
            return ""
        sec = self.pending_bytes() / (done / span)
        return _("noch ca. {0} min").format(max(1, round(sec / 60))) if sec >= 60 else _("noch < 1 min")

    # ---- Speichern / Laden -------------------------------------------------------
    def save(self):
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            data = []
            for b in self.batches.values():
                d = dict(b)
                d["finished"] = sorted(b["finished"])
                d["status"] = {str(k): v for k, v in b["status"].items()}
                data.append(d)
            tmp = STATE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            os.replace(tmp, STATE_FILE)
        except OSError as e:
            self.main.log(_("Warteschlange konnte nicht gespeichert werden: {0}").format(e))

    def load(self):
        try:
            with open(STATE_FILE, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return
        for d in data:
            d["finished"] = set(d.get("finished", []))
            d["status"] = {int(k): v for k, v in d.get("status", {}).items()}
            self.batches[d["id"]] = d
            for i, t in enumerate(d["tasks"]):
                if i not in d["finished"]:
                    self.q.append((d["id"], i, t))
        if self.q:
            self.main.log(_("Hintergrund: {0} Dateien vom letzten Mal – geht gleich weiter.").format(len(self.q)))
            QTimer.singleShot(2500, self.start)
        self.changed.emit()

    # ---- Steuerung ---------------------------------------------------------------
    def add(self, tasks: list[dict], cleanup: dict, root: str, title: str):
        for t in tasks:
            try:
                t["size"] = os.path.getsize(t["src"])
            except OSError:
                t["size"] = 0
        bid = uuid.uuid4().hex[:8]
        b = {"id": bid, "title": title, "root": root, "tasks": tasks, "total": len(tasks), "done": 0,
             "finished": set(), "status": {}, "cleanup": cleanup, "created": time.time()}
        self.batches[bid] = b
        with self.lock:
            for i, t in enumerate(tasks):
                self.q.append((bid, i, t))
        self.save()
        self.changed.emit()
        self.start()

    def start(self):
        if self.thread is not None:
            return
        with self.lock:
            if not self.q:
                self.retry.stop()
                return
            root = next((self.batches[b]["root"] for b, _x, _x in self.q if b in self.batches), "")
        if root and nas.probe(root, timeout=3.0, use_cache=False) != nas.OK:
            self._pause(_("rohdaten nicht erreichbar"))
            return
        self.paused_reason = ""
        self.retry.stop()
        self.thread = QThread()
        self.worker = _Worker(self.q, self.lock, root)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self._progress)
        self.worker.paused.connect(self._pause)
        self.worker.log.connect(self.main.log)
        self.worker.finished.connect(self.thread.quit)
        self.thread.finished.connect(self._thread_done)
        self.thread.start()
        self.changed.emit()

    def _pause(self, reason: str):
        if not self.paused_reason:
            self.main.log(_("Hintergrund pausiert: {0}. Neuer Versuch jede Minute.").format(reason))
        self.paused_reason = reason
        self.retry.start()
        self.changed.emit()

    def _progress(self, bid, idx, status, name, size):
        b = self.batches.get(bid)
        if not b:
            return
        b["finished"].add(idx)
        b["status"][idx] = status
        b["done"] = len(b["finished"])
        self._rate.append((time.time(), size))
        self._dirty += 1
        if self._dirty >= 5:
            self._dirty = 0
            self.save()
        if b["done"] >= b["total"]:
            self._finish_batch(b)
        self.changed.emit()

    def _thread_done(self):
        if self.thread is not None and not self.thread.isFinished() and not self.thread.wait(200):
            return
        self.thread = None
        self.worker = None
        self.save()
        with self.lock:
            more = bool(self.q)
        if more and not self.paused_reason:
            self.start()
        self.changed.emit()

    def _finish_batch(self, b: dict):
        counts = collections.Counter(b["status"].values())
        bad = counts.get("error", 0) + counts.get("conflict", 0)
        c = b.get("cleanup") or {}
        if not bad:
            for z, folder in c.get("zips", []):
                shutil.rmtree(folder, ignore_errors=True)
                if c.get("trash_zip") and os.path.exists(z):
                    try:
                        parked = remove_file(z, "trash")
                        self.main.log(_("ZIP in den Papierkorb: {0}").format(os.path.basename(z)) if not parked else
                                      _("ZIP verschoben nach {0} (das Laufwerk hat keinen Papierkorb)").format(parked))
                    except Exception as e:
                        self.main.log(_("ZIP konnte nicht in den Papierkorb: {0}").format(e))
            for folder in c.get("folders", []):
                shutil.rmtree(folder, ignore_errors=True)
        size = sum(t.get("size", 0) for t in b["tasks"])
        txt = (_("{0}: {1} von {2} dateien fertig ({3})").format(b['title'], counts.get('ok', 0) + counts.get('already', 0), b['total'], human_size(size)))
        if bad:
            txt += _(" · {0} mit fehler – originale und zip bleiben erhalten").format(bad)
        self.main.log(_("Hintergrund fertig – ") + txt)
        self.main.notify(_("rohdaten ") + (_("fertig") if not bad else _("mit fehlern")), txt)
        if not bad:
            del self.batches[b["id"]]
        else:
            b["finished_at"] = time.time()
        self.save()
        self.batch_done.emit(b)

    def retry_failed(self):
        n = 0
        with self.lock:
            for bid, idx in self.failures():
                b = self.batches[bid]
                b["finished"].discard(idx)
                b["status"].pop(idx, None)
                b["done"] = len(b["finished"])
                self.q.append((bid, idx, b["tasks"][idx]))
                n += 1
        self.save()
        self.changed.emit()
        self.start()
        return n

    def forget_failed(self):
        for bid in [bid for bid, b in self.batches.items() if b["done"] >= b["total"]]:
            del self.batches[bid]
        self.save()
        self.changed.emit()

    def stop(self, wait_ms: int = 15000):
        """Beim Beenden: aktuelle Datei fertig machen, Rest bleibt gespeichert."""
        self.retry.stop()
        if self.worker is not None:
            self.worker.stop()
        if self.thread is not None:
            self.thread.quit()
            self.thread.wait(wait_ms)
        self.save()
