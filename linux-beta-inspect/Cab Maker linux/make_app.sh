#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT_DIR"
APP_NAME="Pincab Toolset"
MODE="${1:-onedir}"
VERSION="${2:-0.1.0}"

if [ "$(uname -s)" != "Linux" ]; then
  echo "Linux build must be run on a Linux host."
  echo "Current host: $(uname -s)"
  echo "Use Ubuntu (or another Linux distro), then run: ./make_app.sh"
  exit 1
fi

if ! python3 -m PyInstaller --version >/dev/null 2>&1; then
  echo "PyInstaller not found for python3. Install with: python3 -m pip install pyinstaller"
  exit 1
fi

rm -rf "$ROOT_DIR/build" "$ROOT_DIR/dist"

if [ "$MODE" = "onedir" ]; then
  python3 -m PyInstaller --noconfirm "$ROOT_DIR/Pincab Toolset.spec"

  APP_DIR="$ROOT_DIR/dist/$APP_NAME"
  if [ ! -d "$APP_DIR" ]; then
    echo "Build did not create expected output: $APP_DIR"
    exit 1
  fi

  TARBALL="$ROOT_DIR/dist/Pincab-Toolset-linux.tar.gz"
  tar -C "$ROOT_DIR/dist" -czf "$TARBALL" "$APP_NAME"

  echo "Built Linux app directory:"
  echo "$APP_DIR"
  echo "Packaged tarball:"
  echo "$TARBALL"
  exit 0
fi

if [ "$MODE" = "onefile" ]; then
  python3 -m PyInstaller \
    --noconfirm \
    --clean \
    --onefile \
    --windowed \
    --name "$APP_NAME" \
    --paths "$ROOT_DIR/vendor" \
    --add-data "$ROOT_DIR/firmwares:firmwares" \
    --add-data "$ROOT_DIR/assets:assets" \
    --add-data "$ROOT_DIR/vendor-tools:vendor-tools" \
    --hidden-import pyftdi \
    --hidden-import pyftdi.gpio \
    --hidden-import usb \
    --hidden-import usb.core \
    --hidden-import usb.util \
    --hidden-import serial \
    --collect-submodules esptool \
    "$ROOT_DIR/pincab_toolset.py"

  ONEFILE_BIN="$ROOT_DIR/dist/$APP_NAME"
  if [ ! -f "$ONEFILE_BIN" ]; then
    echo "Build did not create expected output: $ONEFILE_BIN"
    exit 1
  fi

  TARBALL="$ROOT_DIR/dist/Pincab-Toolset-linux-onefile.tar.gz"
  tar -C "$ROOT_DIR/dist" -czf "$TARBALL" "$APP_NAME"

  echo "Built Linux single executable:"
  echo "$ONEFILE_BIN"
  echo "Packaged tarball:"
  echo "$TARBALL"
  exit 0
fi

if [ "$MODE" = "slim" ]; then
  if ! command -v zip >/dev/null 2>&1; then
    echo "zip command not found. Install with: sudo apt install -y zip"
    exit 1
  fi

  python3 -m PyInstaller --noconfirm "$ROOT_DIR/Pincab Toolset.spec"

  APP_DIR="$ROOT_DIR/dist/$APP_NAME"
  if [ ! -d "$APP_DIR" ]; then
    echo "Build did not create expected output: $APP_DIR"
    exit 1
  fi

  rm -rf \
    "$APP_DIR/_internal/PySide6/Qt/translations" \
    "$APP_DIR/_internal/PySide6/Qt/qml" \
    "$APP_DIR/PySide6/Qt/translations" \
    "$APP_DIR/PySide6/Qt/qml" \
    "$APP_DIR/translations" \
    "$APP_DIR/qml"

  ARCH_RAW="$(uname -m)"
  ARCH_TAG="$ARCH_RAW"
  if [ "$ARCH_RAW" = "x86_64" ]; then
    ARCH_TAG="x64"
  elif [ "$ARCH_RAW" = "aarch64" ] || [ "$ARCH_RAW" = "arm64" ]; then
    ARCH_TAG="arm64"
  fi

  RELEASE_BASENAME="pincab-toolset-v${VERSION}-linux-${ARCH_TAG}-slim"
  RELEASE_DIR="$ROOT_DIR/dist/$RELEASE_BASENAME"
  ZIP_NAME="${RELEASE_BASENAME}.zip"

  rm -rf "$RELEASE_DIR"
  mkdir -p "$RELEASE_DIR"
  cp -a "$APP_DIR"/. "$RELEASE_DIR"/

  (
    cd "$ROOT_DIR/dist"
    rm -f "$ZIP_NAME"
    zip -9 -r "$ZIP_NAME" "$RELEASE_BASENAME"
  )

  echo "Built Linux slim package:"
  echo "$ROOT_DIR/dist/$ZIP_NAME"
  echo "Portable runtime folder:"
  echo "$RELEASE_DIR"
  exit 0
fi

echo "Unknown mode: $MODE"
echo "Usage: ./make_app.sh [onedir|onefile|slim] [version-for-slim]"
exit 1
