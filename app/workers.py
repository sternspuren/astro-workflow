# Astro Workflow – Copyright (C) 2026 Holger Cleve · https://sternspuren.com
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hintergrundarbeiten: ZIP entpacken und Dateien sicher übernehmen."""
from __future__ import annotations

from i18n import _

import hashlib
import os
import time
import shutil
import zipfile

from PySide6.QtCore import QObject, Signal

from imaging import is_image_file, list_images

CHUNK = 4 * 1024 * 1024


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}".replace(".", ",")
        n /= 1024
    return f"{n:.1f} TB"


def file_hash(path: str, cancel_flag=None) -> str:
    h = hashlib.blake2b(digest_size=32)
    with open(path, "rb") as fh:
        while True:
            if cancel_flag is not None and cancel_flag():
                raise InterruptedError
            block = fh.read(CHUNK)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


PARK_DIR = "_papierkorb astro workflow"


def _mount_root(path: str) -> str:
    p = os.path.abspath(path)
    while not os.path.ismount(p) and os.path.dirname(p) != p:
        p = os.path.dirname(p)
    return p


def remove_file(path: str, mode: str) -> str:
    """mode 'trash' = Papierkorb, 'delete' = endgültig.

    Netzlaufwerke (SMB/NAS) haben oft keinen Papierkorb – dann landet die Datei in einem Ordner
    »_papierkorb astro workflow« oben auf demselben Laufwerk (nur verschoben, sofort, nichts gelöscht).
    Rückgabe: der neue Ort in diesem Fall, sonst "".
    """
    if mode != "trash":
        os.remove(path)
        return ""
    try:
        from send2trash import send2trash
        send2trash(path)
        return ""
    except Exception:
        root = _mount_root(path)
        if root in ("/", os.path.abspath(os.sep)) or not os.path.exists(path):
            raise
        rel = os.path.relpath(os.path.abspath(path), root)
        dst = os.path.join(root, PARK_DIR, rel)
        if os.path.exists(dst):
            base, ext = os.path.splitext(dst)
            dst = f"{base} {time.strftime('%Y%m%d-%H%M%S')}{ext}"
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(path, dst)
        return dst


def remove_folder_if_empty(folder: str) -> bool:
    try:
        for junk in (".DS_Store",):
            p = os.path.join(folder, junk)
            if os.path.isfile(p):
                os.remove(p)
        if not os.listdir(folder):
            os.rmdir(folder)
            return True
    except OSError:
        pass
    return False


def folder_files(folder: str, images_only: bool) -> list[str]:
    if images_only:
        return list_images(folder)
    try:
        names = sorted(n for n in os.listdir(folder) if not n.startswith("."))
    except OSError:
        return []
    return [os.path.join(folder, n) for n in names if os.path.isfile(os.path.join(folder, n))]


class UnzipWorker(QObject):
    progress = Signal(int, int, str)
    log = Signal(str)
    finished = Signal(bool, str)        # Erfolg, Ordner mit den meisten Bildern

    def __init__(self, zip_path: str, dest_dir: str, trash_zip: bool):
        super().__init__()
        self.zip_path = zip_path
        self.dest_dir = dest_dir
        self.trash_zip = trash_zip
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            os.makedirs(self.dest_dir, exist_ok=True)
            dest_real = os.path.realpath(self.dest_dir)
            with zipfile.ZipFile(self.zip_path) as z:
                members = [m for m in z.infolist()
                           if not m.is_dir()
                           and not m.filename.startswith("__MACOSX/")
                           and not os.path.basename(m.filename).startswith("._")]
                total = len(members)
                self.log.emit(_("ZIP enthält {0} Dateien ({1}).").format(total, human_size(sum(m.file_size for m in members))))
                for i, m in enumerate(members, 1):
                    if self._cancel:
                        self.log.emit(_("Entpacken abgebrochen."))
                        self.finished.emit(False, "")
                        return
                    target = os.path.realpath(os.path.join(dest_real, m.filename))
                    if not target.startswith(dest_real + os.sep):
                        self.log.emit(_("Übersprungen (unsicherer Pfad): {0}").format(m.filename))
                        continue
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    part = target + ".part"
                    # Beim Lesen prüft zipfile die CRC-Prüfsumme jeder Datei
                    with z.open(m) as src, open(part, "wb") as dst:
                        shutil.copyfileobj(src, dst, CHUNK)
                    os.replace(part, target)
                    self.progress.emit(i, total, os.path.basename(m.filename))
            self.log.emit(_("Alle Dateien entpackt, Prüfsummen (CRC) in Ordnung."))

            best_dir, best_n = self.dest_dir, -1
            for root, dirs, files in os.walk(self.dest_dir):
                n = sum(1 for f in files if is_image_file(f))
                if n > best_n:
                    best_dir, best_n = root, n
            self.log.emit(_("{0} Bilder in {1}").format(max(best_n, 0), best_dir))

            if self.trash_zip:
                try:
                    remove_file(self.zip_path, "trash")
                    self.log.emit(_("ZIP-Datei in den Papierkorb gelegt."))
                except Exception as e:
                    self.log.emit(_("ZIP konnte nicht in den Papierkorb gelegt werden: {0}").format(e))
            self.finished.emit(True, best_dir)
        except zipfile.BadZipFile as e:
            self.log.emit(_("FEHLER: Die ZIP-Datei ist beschädigt ({0}). Bitte nicht im Gerät löschen!").format(e))
            self.finished.emit(False, "")
        except Exception as e:
            self.log.emit(_("FEHLER beim Entpacken: {0}").format(e))
            self.finished.emit(False, "")


class TransferWorker(QObject):
    """Kopiert Dateien in den Bearbeitungsordner, prüft sie und entfernt danach die Quellen."""
    progress = Signal(int, int, str)
    log = Signal(str)
    finished = Signal(dict)

    def __init__(self, src_dir: str, dst_dir: str, images_only: bool, delete_mode: str,
                 remove_empty_src: bool, raw_dir: str | None, files: list[str] | None = None):
        super().__init__()
        self.files = files          # optional: genau diese Dateien statt des ganzen Ordners
        self.src_dir = src_dir
        self.dst_dir = dst_dir
        self.images_only = images_only
        self.delete_mode = delete_mode
        self.remove_empty_src = remove_empty_src
        self.raw_dir = raw_dir
        self._cancel = False
        self.force_copy = False     # nur für Tests: Laufwerkswechsel simulieren

    def cancel(self):
        self._cancel = True

    def _cancelled(self):
        return self._cancel

    def run(self):
        res = {"copied": 0, "moved": 0, "identical": 0, "conflicts": 0, "errors": 0,
               "removed": 0, "raw_removed": 0, "cancelled": False}
        files = list(self.files) if self.files is not None else folder_files(self.src_dir, self.images_only)
        total = len(files)
        os.makedirs(self.dst_dir, exist_ok=True)
        same_device = not self.force_copy and os.stat(self.src_dir).st_dev == os.stat(self.dst_dir).st_dev
        verified: list[str] = []      # Quelldateien, die sicher im Ziel liegen und entfernt werden dürfen

        self.log.emit(_("Übernehme {0} Dateien nach {1}").format(total, self.dst_dir)
                      + (_(" (gleiches Laufwerk: wird direkt verschoben)") if same_device else _(" (anderes Laufwerk: kopieren und prüfen)")))
        try:
            for i, src in enumerate(files, 1):
                if self._cancel:
                    raise InterruptedError
                name = os.path.basename(src)
                dst = os.path.join(self.dst_dir, name)
                self.progress.emit(i - 1, total, name)
                try:
                    if os.path.exists(dst):
                        if os.path.getsize(dst) == os.path.getsize(src) and \
                                file_hash(dst, self._cancelled) == file_hash(src, self._cancelled):
                            res["identical"] += 1
                            verified.append(src)
                            self.log.emit(_("Schon vorhanden (identisch): {0}").format(name))
                        else:
                            res["conflicts"] += 1
                            self.log.emit(_("KONFLIKT – im Ziel liegt eine andere Datei gleichen Namens, Quelle bleibt erhalten: {0}").format(name))
                        continue
                    if same_device:
                        os.rename(src, dst)
                        res["moved"] += 1
                        continue
                    part = dst + ".part"
                    shutil.copyfile(src, part)
                    shutil.copystat(src, part)
                    if file_hash(src, self._cancelled) != file_hash(part, self._cancelled):
                        os.remove(part)
                        res["errors"] += 1
                        self.log.emit(_("FEHLER – Kopie weicht ab, Quelle bleibt erhalten: {0}").format(name))
                        continue
                    os.replace(part, dst)
                    res["copied"] += 1
                    verified.append(src)
                except InterruptedError:
                    raise
                except Exception as e:
                    res["errors"] += 1
                    self.log.emit(_("FEHLER bei {0}: {1}").format(name, e))
                    try:
                        if os.path.exists(dst + ".part"):
                            os.remove(dst + ".part")
                    except OSError:
                        pass
        except InterruptedError:
            res["cancelled"] = True
            self.log.emit(_("Übernahme abgebrochen – es wurden keine Quelldateien entfernt."))
            try:
                for f in os.listdir(self.dst_dir):
                    if f.endswith(".part"):
                        os.remove(os.path.join(self.dst_dir, f))
            except OSError:
                pass
            self.finished.emit(res)
            return

        self.progress.emit(total, total, "")

        # Phase 2: Quellen entfernen – erst nachdem alles kopiert und geprüft ist
        if verified:
            what = _("in den Papierkorb") if self.delete_mode == "trash" else _("endgültig gelöscht")
            for src in verified:
                try:
                    remove_file(src, self.delete_mode)
                    res["removed"] += 1
                except Exception as e:
                    res["errors"] += 1
                    self.log.emit(_("Quelle konnte nicht entfernt werden: {0} – {1}").format(os.path.basename(src), e))
            self.log.emit(_("{0} geprüfte Quelldateien {1}.").format(res['removed'], what))

        if self.remove_empty_src and remove_folder_if_empty(self.src_dir):
            self.log.emit(_("Leerer Ordner entfernt: {0}").format(self.src_dir))

        if self.raw_dir:
            if res["errors"] or res["conflicts"]:
                self.log.emit(_("Rohbilder wurden NICHT entfernt, weil es Fehler oder Konflikte gab."))
            elif os.path.isdir(self.raw_dir):
                for f in list_images(self.raw_dir):
                    try:
                        remove_file(f, self.delete_mode)
                        res["raw_removed"] += 1
                    except Exception as e:
                        self.log.emit(_("Rohbild konnte nicht entfernt werden: {0} – {1}").format(os.path.basename(f), e))
                self.log.emit(_("{0} Rohbilder aus {1} entfernt.").format(res['raw_removed'], self.raw_dir))
                if remove_folder_if_empty(self.raw_dir):
                    self.log.emit(_("Leerer Ordner entfernt: {0}").format(self.raw_dir))

        self.finished.emit(res)
