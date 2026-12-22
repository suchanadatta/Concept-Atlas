#!/usr/bin/env bash
# One-line progress of the current wave: tasks done/total, checker passes, failures.
#   progress.sh [wave_dir]   (default: the newest wave)
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
KG="${BMORAL_KG2:-$REPO-kg2}"
W="${1:-$(ls -td "$KG"/waves/*/ 2>/dev/null | head -1)}"
W="${W%/}"
total=$(cat "$W"/tasks-*.txt 2>/dev/null | grep -c .)
reports=$(ls "$W"/out-*/[0-9]*.md 2>/dev/null | wc -l)
ok=$(grep -l 'status: ok' "$W"/out-*/[0-9]*.md 2>/dev/null | wc -l)
fail=$(grep -lE 'status: (FAILED|TIMEOUT)' "$W"/out-*/[0-9]*.md 2>/dev/null | wc -l)
live=$(pgrep -fc "opencode run .*$(basename "$W")" 2>/dev/null)
echo "$(date +%H:%M) $(basename "$W"): $reports/$total finished ($ok ok, $fail failed/timeout), $((live/2)) workers live"
