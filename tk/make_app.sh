#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="$ROOT_DIR/../.venv/bin/python"
if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="python3"
fi

if ! "$PYTHON_BIN" -c "import PyInstaller" >/dev/null 2>&1; then
  echo "PyInstaller not found for $PYTHON_BIN. Install with: $PYTHON_BIN -m pip install pyinstaller"
  exit 1
fi

rm -rf "$ROOT_DIR/build/Pincab Toolset Tk" "$ROOT_DIR/dist/Pincab Toolset Tk"
"$PYTHON_BIN" -m PyInstaller \
  --noconfirm \
  --windowed \
  --name "Pincab Toolset Tk" \
  --icon "$ROOT_DIR/../assets/AledCabMaker.png" \
  --add-data "$ROOT_DIR/../assets:assets" \
  --add-data "$ROOT_DIR/../firmwares:firmwares" \
  --add-data "/home/mf/Downloads/PinscapePico-v1.0.1-20260120/PinscapePico-pico.uf2:firmwares/pico" \
  "$ROOT_DIR/pincab_toolset_tk.py"

echo "Built Tk app folder:"
echo "$ROOT_DIR/dist/Pincab Toolset Tk"
