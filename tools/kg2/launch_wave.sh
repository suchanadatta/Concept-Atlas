#!/usr/bin/env bash
# Launch one swarm.sh per Token Router key over a wave laid out by prepare_wave.py.
#
#   launch_wave.sh <wave_dir> [jobs_per_key=5] [timeout_s=5400] [agent=kg-extractor]
#   KG_VARIANT=nothink   model variant (nothink = reasoning off)
#   KG_MODEL=...         model id at the provider (default: the one the atlas was built with)
#   KG_KEYS=12           how many keys setup_opencode.py configured
#
# Each key runs its own task file with -j jobs_per_key workers, so the whole
# wave runs up to KG_KEYS x jobs_per_key workers at once. Tasks planned for a key
# listed in dead_keys.txt are dealt out to the live keys first; a key whose
# worker reports that it has expired is added to that list after the wave. Blocks until every key's
# swarm has finished, then prints a one-line summary per key.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
KG="${BMORAL_KG2:-$REPO-kg2}"
wave="$(realpath "$1")"; jobs="${2:-5}"; tmo="${3:-5400}"; agent="${4:-kg-extractor}"
model_id="${KG_MODEL:-deepseek/deepseek-v4.1-flash-1017-free}"
# every worker talks to the swarm's own opencode server; start it if it is not up
"$HERE/swarm_server.sh" start >/dev/null || { echo "the opencode server did not start" >&2; exit 1; }
export SWARM_SERVER="http://127.0.0.1:${KG_PORT:-4799}" SWARM_SERVER_PASS_FILE="$KG/.server-pass"
export XDG_DATA_HOME="${KG_CLIENT_DATA:-$KG/opencode-client-data}"   # the clients' own store, off the home disk
mkdir -p "$XDG_DATA_HOME"
dead_file="$KG/dead_keys.txt"
if [ -s "$dead_file" ]; then
  live=()
  for i in $(seq 0 $((${KG_KEYS:-12} - 1))); do grep -qx "tokenrouter-$i" "$dead_file" || live+=("tokenrouter-$i"); done
  n=0
  while IFS= read -r p; do
    f="$wave/tasks-$p.txt"
    [ -n "$p" ] && [ -e "$f" ] || continue
    k=0
    while IFS= read -r line; do
      [ -n "$line" ] || continue
      echo "$line" >> "$wave/tasks-${live[$((n % ${#live[@]}))]}.txt"
      n=$((n + 1)); k=$((k + 1))
    done < "$f"
    mv "$f" "$wave/dead-$p.txt"
    echo "dead key $p: its $k tasks dealt out to ${#live[@]} live keys"
  done < "$dead_file"
fi
pids=()
for f in "$wave"/tasks-*.txt; do
  [ -e "$f" ] || continue
  prov="$(basename "$f" .txt)"; prov="${prov#tasks-}"
  out="$wave/out-$prov"; mkdir -p "$out"
  nohup "$HERE/swarm.sh" -a "$agent" -m "$prov/$model_id${KG_VARIANT:+#$KG_VARIANT}" -j "$jobs" -t "$tmo" \
        -d "$wave" -o "$out" -f "$f" > "$wave/swarm-$prov.log" 2>&1 &
  pids+=($!)
  echo "launched $prov pid $! ($(wc -l < "$f") tasks)"
  sleep 2   # stagger start-up so workers do not race on opencode's store
done
echo "${pids[*]}" > "$wave/pids"
for p in "${pids[@]}"; do wait "$p"; done
echo "=== wave finished $(date -Is)"
for l in "$wave"/swarm-*.log; do echo "$(basename "$l"): $(grep -c '\[ok\]' "$l") ok, $(grep -c '\[FAIL\]' "$l") fail"; done
# a key that has expired or been revoked fails every task in seconds: list it so
# the next wave (and this wave's retry pass) leaves it out
for d in "$wave"/out-tokenrouter-*; do
  [ -d "$d" ] || continue
  p="${d##*/out-}"
  failed=$(grep -lE 'status: FAILED' "$d"/[0-9]*.md 2>/dev/null)
  if [ -n "$failed" ] && grep -qiE 'API key has expired|invalid api key|api key (is )?(revoked|disabled)' $failed; then
    grep -qx "$p" "$dead_file" 2>/dev/null || { echo "$p" >> "$dead_file"; echo "key $p reported expired: added to $dead_file"; }
  fi
done
