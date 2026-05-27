#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="$ROOT_DIR/../.venv/bin/python"
if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="python3"
fi

PICO_UF2_PATH="$ROOT_DIR/../firmwares/pico/PinscapePico-pico.uf2"
if [[ ! -f "$PICO_UF2_PATH" ]]; then
  PICO_UF2_PATH=""
fi

if ! "$PYTHON_BIN" -c "import PyInstaller" >/dev/null 2>&1; then
  echo "PyInstaller not found for $PYTHON_BIN. Install with: $PYTHON_BIN -m pip install pyinstaller"
  exit 1
fi

if ! "$PYTHON_BIN" -c "import tkinter" >/dev/null 2>&1; then
  echo "tkinter is not available for $PYTHON_BIN."
  echo "Install the OS Tk package first, for example on Ubuntu: sudo apt install -y python3-tk"
  exit 1
fi

rm -rf "$ROOT_DIR/build/Pincab Toolset Tk" "$ROOT_DIR/dist/Pincab Toolset Tk"
PYINSTALLER_CMD=(
  "$PYTHON_BIN" -m PyInstaller
  --noconfirm
  --windowed
  --name "Pincab Toolset Tk"
  --icon "$ROOT_DIR/../assets/AledCabMaker.png"
  --add-data "$ROOT_DIR/../assets:assets"
  --add-data "$ROOT_DIR/../firmwares:firmwares"
)

if [[ -n "$PICO_UF2_PATH" ]]; then
  PYINSTALLER_CMD+=(--add-data "$PICO_UF2_PATH:firmwares/pico")
else
  echo "Optional Pico UF2 not found at $ROOT_DIR/../firmwares/pico/PinscapePico-pico.uf2; continuing without bundling it."
fi

PYINSTALLER_CMD+=("$ROOT_DIR/pincab_toolset_tk.py")
"${PYINSTALLER_CMD[@]}"

echo "Built Tk app folder:"
echo "$ROOT_DIR/dist/Pincab Toolset Tk"
