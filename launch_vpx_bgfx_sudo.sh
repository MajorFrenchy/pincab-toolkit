#!/usr/bin/env bash
set -euo pipefail

APP="/Applications/VPinballX_BGFX.app/Contents/MacOS/VPinballX_BGFX"

if [[ ! -x "$APP" ]]; then
  echo "Error: VPX binary not found or not executable: $APP" >&2
  exit 1
fi

exec sudo "$APP" "$@"
