#!/bin/zsh
set -euo pipefail

LOG="/tmp/vpx-dof.log"
APP="/Applications/VPinballX_BGFX.app/Contents/MacOS/VPinballX_BGFX"

{
  echo "---- $(date) ----"
  echo "ARGS: $#"
} >> "$LOG"

for f in "$@"; do
  # Finder may pass file:// URLs; normalize to a path.
  if [[ "$f" == file://* ]]; then
    f="$(/usr/bin/python3 - <<'PY' "$f"
import sys, urllib.parse as u
url = sys.argv[1]
print(u.urlparse(url).path)
PY
)"
  fi

  echo "FILE: $f" >> "$LOG"

  if [[ ! -x "$APP" ]]; then
    echo "ERROR: VPX binary not found: $APP" >> "$LOG"
    continue
  fi
  if [[ ! -f "$f" ]]; then
    echo "ERROR: Table not found: $f" >> "$LOG"
    continue
  fi

  sudo -n env \
    HOME="/Users/MF" \
    USER="MF" \
    LOGNAME="MF" \
    DOF_TRACE_INPUT=1 \
    DOF_FORCE_OFF_MS=1200 \
    "$APP" \
    "$f" >> "$LOG" 2>&1
  echo "EXIT:$?" >> "$LOG"
done
