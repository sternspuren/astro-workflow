#!/bin/bash
# Astro Workflow – Mac-App lokal bauen (wenn GitHub gerade keinen Mac-Runner hat).
#
# Aufruf im Terminal:
#   curl -fsSL https://raw.githubusercontent.com/sternspuren/astro-workflow/main/packaging/mac-lokal-bauen.sh | bash
# oder aus einem vorhandenen Klon:
#   bash packaging/mac-lokal-bauen.sh            nur bauen
#   bash packaging/mac-lokal-bauen.sh --installieren   bauen und nach /Programme kopieren
#
# Braucht: Apple-Silicon-Mac, Python 3.10 oder neuer (am besten von python.org), git.
# Alles Benötigte landet in ~/Developer/astro-workflow (Quellcode) und ~/.astro-workflow-build (Python-Umgebung).
set -euo pipefail
# Alles in { … } – bash liest das Skript so vorab ganz ein. Wichtig, weil »git pull« unten diese Datei ersetzen kann.
{

INSTALL=0
[ "${1:-}" = "--installieren" ] && INSTALL=1

say() { printf '\n\033[1;33m▸ %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31m✖ %s\033[0m\n' "$*"; exit 1; }

[ "$(uname -s)" = "Darwin" ] || die "Das geht nur auf einem Mac."
[ "$(uname -m)" = "arm64" ] || echo "Hinweis: kein Apple Silicon – die App wird für $(uname -m) gebaut."

# 1 · Quellcode: vorhandenen Klon nehmen oder holen / aktualisieren
HERE="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
if [ -n "$HERE" ] && [ -f "$HERE/../app/astro_workflow.py" ]; then
  REPO="$(cd "$HERE/.." && pwd)"
else
  REPO="$HOME/Developer/astro-workflow"
fi
command -v git >/dev/null || die "git fehlt – im Terminal »xcode-select --install« ausführen und danach erneut starten."
if [ -d "$REPO/.git" ]; then
  say "Quellcode aktualisieren ($REPO)"
  git -C "$REPO" pull --ff-only || die "git pull ging nicht – gibt es dort eigene Änderungen?"
else
  say "Quellcode holen nach $REPO"
  mkdir -p "$(dirname "$REPO")"
  git clone https://github.com/sternspuren/astro-workflow.git "$REPO"
fi
cd "$REPO"
VERSION=$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' app/astro_workflow.py)
echo "Astro Workflow $VERSION"

# 2 · Python suchen (python.org oder Homebrew bevorzugt, mindestens 3.10)
PY=""
for c in python3.13 python3.12 python3.11 python3.10 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /opt/homebrew/bin/python3 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
[ -n "$PY" ] || die "Kein Python 3.10+ gefunden. Bitte von https://www.python.org/downloads/macos/ installieren (Installer, ca. 2 Minuten) und dieses Skript noch einmal starten."
echo "Python: $PY ($("$PY" --version))"

# 3 · eigene Python-Umgebung, Pakete
VENV="$HOME/.astro-workflow-build/venv"
if [ ! -x "$VENV/bin/python" ]; then
  say "Python-Umgebung anlegen"
  "$PY" -m venv "$VENV"
fi
say "Pakete installieren (beim ersten Mal einige Minuten)"
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet -r app/requirements.txt pyinstaller

# 4 · bauen
say "App bauen"
# »….noindex«: Spotlight und die App-Suche übergehen diesen Ordner – sonst taucht die App doppelt auf
DIST="dist.noindex"
# laufende App beenden – sonst lässt macOS ihren Ordner nicht löschen
osascript -e 'tell application "Astro Workflow" to quit' 2>/dev/null || true
sleep 1
for d in build dist "$DIST"; do
  [ -e "$d" ] || continue
  rm -rf "$d" 2>/dev/null || { mv "$d" "$HOME/.Trash/$d-$(date +%H%M%S)" 2>/dev/null || die "»$d« lässt sich nicht entfernen – bitte Astro Workflow beenden und den Ordner $REPO/$d von Hand in den Papierkorb legen."; }
done
"$VENV/bin/pyinstaller" packaging/astro_workflow.spec --noconfirm --distpath "$DIST" --workpath build --log-level WARN
APPDIR="$DIST/Astro Workflow.app"
[ -d "$APPDIR" ] || die "Bauen fehlgeschlagen – siehe Meldungen oben."

# 5 · Selbsttest wie auf GitHub (alle Phasen, beide Sprachen)
say "Selbsttest"
for L in de en; do
  LOG="$(mktemp)"
  QT_QPA_PLATFORM=offscreen ASTRO_WORKFLOW_LANG=$L ASTRO_WORKFLOW_SMOKE="$LOG" "$APPDIR/Contents/MacOS/Astro Workflow" \
    || { cat "$LOG"; die "Selbsttest ($L) fehlgeschlagen."; }
  grep "smoke ok" "$LOG" || { cat "$LOG"; die "Selbsttest ($L) ohne Erfolgsmeldung."; }
done

# 6 · ad-hoc signieren (nötig auf Apple Silicon), packen
codesign --force --deep --sign - "$APPDIR" 2>/dev/null || true
mkdir -p out
cp docs/LIESMICH-mac.txt "$DIST/Bitte zuerst lesen.txt"
ZIP="out/Astro-Workflow-$VERSION-mac.zip"
rm -f "$ZIP"
(cd "$DIST" && ditto -c -k --keepParent "Astro Workflow.app" "../$ZIP" && zip -q "../$ZIP" "Bitte zuerst lesen.txt")

if [ $INSTALL = 1 ]; then
  say "Nach /Applications kopieren"
  rm -rf "/Applications/Astro Workflow.app"
  ditto "$APPDIR" "/Applications/Astro Workflow.app"
  echo "Installiert: /Applications/Astro Workflow.app"
fi

say "Fertig: Astro Workflow $VERSION"
echo "App:  $REPO/$APPDIR"
echo "Zip:  $REPO/$ZIP   (zum Weitergeben)"
open -R "$REPO/$APPDIR" 2>/dev/null || true
exit 0
}
