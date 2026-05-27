#!/bin/zsh
set -euo pipefail
export LC_ALL=C
export LANG=C
export LC_CTYPE=C

BASE_DIR="$(cd "$(dirname "$0")" && pwd)"
BASELINE="$BASE_DIR/.diff_baseline.sha256"
WATCH="$BASE_DIR/diff_watch_paths.txt"
VPX_REPO="/Users/MF/Documents/Playground/VPinFE-MacOS/vpinball"

if [[ ! -f "$WATCH" ]]; then
  echo "Missing watch list: $WATCH" >&2
  exit 1
fi

init_baseline() {
  : > "$BASELINE"
  while IFS= read -r p || [[ -n "$p" ]]; do
    [[ -z "$p" || "$p" == \#* ]] && continue
    if [[ -e "$p" ]]; then
      h=$(shasum -a 256 "$p" | awk '{print $1}')
      printf "%s\t%s\n" "$h" "$p" >> "$BASELINE"
    else
      printf "MISSING\t%s\n" "$p" >> "$BASELINE"
    fi
  done < "$WATCH"
  echo "Initialized baseline: $BASELINE"
}

report_manual() {
  typeset -A base
  while IFS=$'\t' read -r h p || [[ -n "$h$p" ]]; do
    [[ -z "$p" ]] && continue
    base[$p]="$h"
  done < "$BASELINE"

  integer changed=0 missing=0 unchanged=0
  echo "Manual Watch Diff"
  while IFS= read -r p || [[ -n "$p" ]]; do
    [[ -z "$p" || "$p" == \#* ]] && continue
    cur="MISSING"
    if [[ -e "$p" ]]; then
      cur=$(shasum -a 256 "$p" | awk '{print $1}')
    fi
    prev="${base[$p]:-UNTRACKED}"
    if [[ "$prev" == "$cur" ]]; then
      unchanged+=1
    elif [[ "$cur" == "MISSING" ]]; then
      missing+=1
      echo "- MISSING: $p"
    else
      changed+=1
      echo "- CHANGED: $p"
    fi
  done < "$WATCH"
  echo "Summary: changed=$changed missing=$missing unchanged=$unchanged"
}

report_git() {
  if git -C "$VPX_REPO" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo
    echo "Git Diff (vpinball tracked files)"
    git -C "$VPX_REPO" diff --numstat | awk '
      BEGIN{f=0;a=0;d=0}
      {f++;a+=$1;d+=$2; printf("- %s (+%s -%s)\n", $3, $1, $2)}
      END{printf("Summary: files=%d added=%d deleted=%d\n", f, a, d)}'
  else
    echo
    echo "Git Diff (vpinball): repo not found"
  fi
}

case "${1:-}" in
  --init)
    init_baseline
    ;;
  --all)
    if [[ ! -f "$BASELINE" ]]; then init_baseline; fi
    report_manual
    report_git
    ;;
  *)
    if [[ ! -f "$BASELINE" ]]; then
      echo "No baseline found. Run: $0 --init"
      exit 1
    fi
    report_manual
    ;;
esac
