#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# One-time setup of ForgeCAD on Linux (counterpart of setup_windows.ps1).
#
#   cd /path/to/forgecad
#   bash scripts/setup_linux.sh
#
# Creates .venv, installs the requirements, runs the tests and the end-to-end
# check, and adds ForgeCAD to the application menu and the desktop, with .fcad
# files opening in it. Safe to run again. Changes nothing outside the user's
# home folder: missing system libraries are reported with the command to fix them.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

step() { printf '\n\033[1;36m=== %s ===\033[0m\n' "$1"; }
fail() { printf '\033[1;31m%s\033[0m\n' "$1"; exit 1; }

step "Checking Python"
PY=""
py_ok() { "$1" -c 'import sys; raise SystemExit(not ((3, 10) <= sys.version_info[:2] <= (3, 13) and sys.maxsize > 2**32))' 2>/dev/null; }
# 3.12 first: it is the version CI tests on.
for candidate in python3.12 python3.13 python3.11 python3.10 python3; do
  command -v "$candidate" >/dev/null 2>&1 && py_ok "$candidate" && { PY="$candidate"; break; }
done
if [[ -z "$PY" ]] && command -v uv >/dev/null 2>&1; then
  uv python install 3.12 >/dev/null 2>&1 && PY="$(uv python find 3.12 2>/dev/null)"
fi
[[ -n "$PY" ]] || fail "Python 3.10 - 3.13 (64-bit) was not found. Install it (for example: sudo apt install python3 python3-venv) and run this script again."
"$PY" -c 'import venv, ensurepip' 2>/dev/null \
  || fail "Python's venv module is missing. Install it (Debian/Ubuntu/Mint: sudo apt install python3-venv) and run this script again."
echo "Using: $PY ($("$PY" --version 2>&1))"

step "Checking system libraries for Qt and the 3D viewport"
# Qt's xcb platform plugin and OCCT/VTK's OpenGL need these shared libraries.
declare -A LIBS=(
  [libGL.so.1]=libgl1 [libEGL.so.1]=libegl1 [libGLU.so.1]=libglu1-mesa
  [libxkbcommon.so.0]=libxkbcommon0 [libxkbcommon-x11.so.0]=libxkbcommon-x11-0
  [libdbus-1.so.3]=libdbus-1-3 [libfontconfig.so.1]=libfontconfig1
  [libxcb-cursor.so.0]=libxcb-cursor0 [libxcb-icccm.so.4]=libxcb-icccm4
  [libxcb-image.so.0]=libxcb-image0 [libxcb-keysyms.so.1]=libxcb-keysyms1
  [libxcb-render-util.so.0]=libxcb-render-util0 [libxcb-xinerama.so.0]=libxcb-xinerama0
  [libxcb-shape.so.0]=libxcb-shape0 [libX11-xcb.so.1]=libx11-xcb1
)
missing=()
for lib in "${!LIBS[@]}"; do
  ldconfig -p 2>/dev/null | grep -q "$lib" || missing+=("${LIBS[$lib]}")
done
if ((${#missing[@]})); then
  echo "Missing system libraries. On Debian, Ubuntu or Mint install them with:"
  echo "  sudo apt install ${missing[*]}"
  echo "(Continuing: the tests run offscreen without most of them, but the application window needs them.)"
else
  echo "All found."
fi

step "Creating the virtual environment (.venv)"
VPY="$ROOT/.venv/bin/python"
[[ -x "$VPY" ]] || "$PY" -m venv .venv || fail "Creating .venv failed (see above)."
"$VPY" -m pip install --upgrade pip
"$VPY" -m pip install -r requirements.txt || fail "Installing the requirements failed (see above)."

step "Running the tests"
QT_QPA_PLATFORM=offscreen "$VPY" -m pytest -q -rs && tests_ok=1 || tests_ok=0

step "End-to-end check on the real geometry kernel"
"$VPY" scripts/verify_milestone1.py out && e2e_ok=1 || e2e_ok=0

step "Example files (examples/)"
"$VPY" -m forgecad.tools.make_examples examples || echo "The example files could not be written (see above); ForgeCAD itself is not affected."

step "Application menu, desktop and .fcad files"
BIN="$HOME/.local/bin"; APPS="$HOME/.local/share/applications"; MIME="$HOME/.local/share/mime"
mkdir -p "$BIN" "$APPS" "$MIME/packages"
cat > "$BIN/forgecad" <<EOF
#!/bin/sh
# Start ForgeCAD:  forgecad [part.fcad]
export PYTHONPATH="$ROOT\${PYTHONPATH:+:\$PYTHONPATH}"
exec "$VPY" -m forgecad "\$@"
EOF
chmod +x "$BIN/forgecad"
cat > "$MIME/packages/forgecad.xml" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="application/x-forgecad">
    <comment>ForgeCAD document</comment>
    <glob pattern="*.fcad"/>
  </mime-type>
</mime-info>
EOF
command -v update-mime-database >/dev/null && update-mime-database "$MIME" >/dev/null 2>&1
cat > "$APPS/forgecad.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=ForgeCAD
GenericName=Parametric 3D CAD
Comment=Parametric mechanical CAD on Open CASCADE
Exec=$BIN/forgecad %f
Icon=applications-engineering
Terminal=false
Categories=Graphics;Engineering;
MimeType=application/x-forgecad;
EOF
command -v xdg-mime >/dev/null && xdg-mime default forgecad.desktop application/x-forgecad 2>/dev/null
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" >/dev/null 2>&1
DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
if [[ -d "$DESK" ]]; then
  cp "$APPS/forgecad.desktop" "$DESK/forgecad.desktop" && chmod +x "$DESK/forgecad.desktop"
  echo "Added ForgeCAD to the application menu and the desktop."
else
  echo "Added ForgeCAD to the application menu."
fi

step "Summary"
echo "Tests:            $( ((tests_ok)) && echo PASSED || echo 'FAILED - see the output above')"
echo "End-to-end check: $( ((e2e_ok)) && echo PASSED || echo 'FAILED - see the output above')"
echo "Start ForgeCAD from the menu or desktop, or:  forgecad   (or .venv/bin/python -m forgecad)"
((tests_ok && e2e_ok)) || exit 1
