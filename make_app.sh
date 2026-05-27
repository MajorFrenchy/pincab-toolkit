#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT_DIR"

if ! python3 -m PyInstaller --version >/dev/null 2>&1; then
  echo "PyInstaller not found for python3. Install with: python3 -m pip install pyinstaller"
  exit 1
fi

rm -rf "$ROOT_DIR/build/Pincab Toolset" "$ROOT_DIR/dist/Pincab Toolset" "$ROOT_DIR/dist/Pincab Toolset.app"
python3 -m PyInstaller --noconfirm "$ROOT_DIR/Pincab Toolset.spec"

if [[ "$(uname -s)" == "Darwin" ]]; then
  echo "Built frozen app bundle:"
  echo "$ROOT_DIR/dist/Pincab Toolset.app"
else
  cat > "$ROOT_DIR/dist/Pincab Toolset/run-linux.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"

HOST_LIBS=(
  "/lib/x86_64-linux-gnu"
  "/usr/lib/x86_64-linux-gnu"
  "/lib"
  "/usr/lib"
)

LD_PARTS=()
for p in "${HOST_LIBS[@]}"; do
  if [[ -d "$p" ]]; then
    LD_PARTS+=("$p")
  fi
done
LD_PARTS+=("$HERE/_internal")

if [[ -n "${LD_LIBRARY_PATH:-}" ]]; then
  LD_PARTS+=("$LD_LIBRARY_PATH")
fi

join_by_colon() {
  local out=""
  local part=""
  for part in "$@"; do
    if [[ -n "$out" ]]; then
      out="${out}:"
    fi
    out="${out}${part}"
  done
  printf '%s' "$out"
}

export LD_LIBRARY_PATH="$(join_by_colon "${LD_PARTS[@]}")"
export QT_PLUGIN_PATH="$HERE/_internal/PySide6/Qt/plugins"
export QT_QPA_PLATFORM_PLUGIN_PATH="$HERE/_internal/PySide6/Qt/plugins/platforms"

exec "$HERE/Pincab Toolset" "$@"
EOF
  chmod +x "$ROOT_DIR/dist/Pincab Toolset/run-linux.sh"
  tar -C "$ROOT_DIR/dist" -czf "$ROOT_DIR/dist/Pincab-Toolset-linux.tar.gz" "Pincab Toolset"
  echo "Built Linux app folder:"
  echo "$ROOT_DIR/dist/Pincab Toolset"
  echo "Launcher:"
  echo "$ROOT_DIR/dist/Pincab Toolset/run-linux.sh"
  echo
  echo "Packaged archive:"
  echo "$ROOT_DIR/dist/Pincab-Toolset-linux.tar.gz"
fi
