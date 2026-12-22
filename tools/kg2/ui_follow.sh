#!/usr/bin/env bash
# Keep the Concept Atlas on the newest map while the pipeline runs.
#
# Each review round ends with maps/rK/atlas.json and the driver's log line
# "round K: delta ... -> CONVERGED|not yet"; the very end writes the final
# map (atlas/atlas.json) and logs "final map:". For each of those this rebuilds
# the UI's data (prepare_atlas.py). The site, the chat's concept tools and the
# search server read that data and reload it when it changes, so nothing has
# to be restarted. Run detached; it exits after the final map is built.
#
#   setsid nohup bash tools/kg2/ui_follow.sh >/dev/null 2>&1 &
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
KG="${BMORAL_KG2:-$REPO-kg2}"
L=$KG/pipeline.log
DONE=$KG/ui_built.txt          # one line per map already built: r2, r3, ..., final
OUT=$KG/ui_follow.log
UI="$REPO/concept_maps/graph-ui"
PY=$REPO/.venv/bin/python
touch "$DONE"

build() {   # $1 atlas.json, $2 tag
    echo "$(date '+%F %T') building the UI data from $1" >> "$OUT"
    if (cd "$UI" && BMORAL_ATLAS="$1" nice -n 5 "$PY" prepare_atlas.py >> "$OUT" 2>&1); then
        echo "$2" >> "$DONE"
        echo "$(date '+%F %T') $2 is live" >> "$OUT"
    else
        echo "$(date '+%F %T') FAILED for $2; will retry" >> "$OUT"
    fi
}

while true; do
    if grep -q ' final map: ' "$L" && [ -s "$KG/atlas/atlas.json" ]; then
        grep -qx final "$DONE" || build "$KG/atlas/atlas.json" final
        grep -qx final "$DONE" && exit 0
    else
        # the newest finished round only; an older one would be replaced at once
        k=$(grep -oE '^[0-9-]+ [0-9:]+ round [0-9]+: delta' "$L" | awk '{print $4}' | tr -d ':' | sort -n | tail -1)
        if [ -n "$k" ] && ! grep -qx "r$k" "$DONE" && [ -s "$KG/maps/r$k/atlas.json" ]; then
            build "$KG/maps/r$k/atlas.json" "r$k"
        fi
    fi
    sleep 60
done
