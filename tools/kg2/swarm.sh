#!/usr/bin/env bash
# Fan N independent tasks out over parallel OpenCode workers. One markdown
# report per task lands in the output folder, and an index.md at the end.
#
#   swarm.sh [opts] "task 1" "task 2" ...
#   swarm.sh [opts] -f tasks.txt          # one task per line, # comments ok
#
#   -m MODEL   opencode provider/model[#variant]   (or $SWARM_MODEL)
#   -a AGENT   opencode agent to run               (default kg-worker)
#   -j N       parallel workers                    (default 4)
#   -d DIR     working dir for workers             (default cwd)
#   -t SEC     per-task timeout                    (default 600)
#   -o DIR     output dir                          (default: a new temp dir)
#
# opencode keeps every worker session in $XDG_DATA_HOME/opencode; a large run
# writes many GB there, so point XDG_DATA_HOME at a big disk.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
model="${SWARM_MODEL:-}"
jobs=4; dir="$PWD"; timeout_s=600; outdir=""; agent="kg-worker"
declare -a tasks=()

while getopts ":m:j:d:t:o:f:a:h" o; do
  case "$o" in
    m) model="$OPTARG" ;;
    j) jobs="$OPTARG" ;;
    d) dir="$OPTARG" ;;
    t) timeout_s="$OPTARG" ;;
    o) outdir="$OPTARG" ;;
    a) agent="$OPTARG" ;;
    f) mapfile -t ft < <(grep -vE '^\s*(#|$)' "$OPTARG"); tasks+=("${ft[@]}") ;;
    h) sed -n '2,17p' "$0"; exit 0 ;;
    :) echo "option -$OPTARG needs an argument" >&2; exit 2 ;;
    \?) echo "unknown option -$OPTARG" >&2; exit 2 ;;
  esac
done
shift $((OPTIND-1))
tasks+=("$@")

[ ${#tasks[@]} -eq 0 ] && { echo "no tasks given; see -h" >&2; exit 2; }
[ -z "$model" ] && { echo "no model: use -m provider/model or set SWARM_MODEL" >&2; exit 2; }
[ -z "$outdir" ] && outdir=$(mktemp -d "${TMPDIR:-/tmp}/swarm-XXXXXX")
mkdir -p "$outdir"

export SWARM_MODEL="$model" SWARM_DIR="$dir" SWARM_TIMEOUT="$timeout_s" SWARM_AGENT="$agent"
export SWARM_WORKER="$HERE/swarm-worker.sh" SWARM_OUT="$outdir"

echo "swarm: ${#tasks[@]} tasks | $jobs parallel | $model | agent=$agent"
echo "out:   $outdir"
start=$(date +%s)

# index tasks so outputs stay stable and ordered
for i in "${!tasks[@]}"; do
  printf '%03d\t%s\0' "$((i+1))" "${tasks[$i]}"
done | xargs -0 -P "$jobs" -I{} bash -c '
  line="$1"; n="${line%%	*}"; task="${line#*	}"
  "$SWARM_WORKER" "$SWARM_OUT/$n.md" "$task" \
    && echo "  [ok]   $n  ${task:0:68}" \
    || echo "  [FAIL] $n  ${task:0:68}"
' _ {}

elapsed=$(( $(date +%s) - start ))
{
  echo "# Swarm run"
  echo "$(date -Is) | ${#tasks[@]} tasks | $jobs parallel | ${elapsed}s"
  echo "model: $model | agent: $agent | dir: $dir"
  echo
  for f in "$outdir"/[0-9]*.md; do
    [ -e "$f" ] || continue
    echo "## $(basename "$f")"
    sed -n '2p;7p' "$f"
    echo
  done
} > "$outdir/index.md"

echo "done in ${elapsed}s -> $outdir/index.md"
