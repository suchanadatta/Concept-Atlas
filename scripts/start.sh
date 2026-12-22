#!/usr/bin/env bash
# Start or stop the three services in the background. Logs and pids in run/.
#
#   bash scripts/start.sh          BMORAL_DEVICE=cpu to search without a GPU
#   bash scripts/start.sh stop
#
# To keep them running across reboots, use tools/install-services.sh instead.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"; PY="$ROOT/.venv/bin/python"; mkdir -p run
[ -f .env ] && { set -a; . ./.env; set +a; }
UI="${ATLAS_UI_PORT:-8788}"; CHAT="${ATLAS_CHAT_PORT:-8793}"; J="${ATLAS_JASPER:-http://127.0.0.1:8790}"; J="${J##*:}"

if [ "${1:-start}" = stop ]; then
  for s in app chat search; do
    if [ -f "run/$s.pid" ] && kill "$(cat "run/$s.pid")" 2>/dev/null; then echo "stopped $s"; fi
    rm -f "run/$s.pid"
  done
  exit 0
fi

for p in "$UI" "$CHAT" "$J"; do
  if ss -ltnH "sport = :$p" 2>/dev/null | grep -q .; then echo "port $p is in use; stop what holds it, or change the port in .env" >&2; exit 1; fi
done
start() {   # name, folder, command...
  local name="$1" dir="$2"; shift 2
  (cd "$dir" && exec setsid nohup "$@" >> "$ROOT/run/$name.log" 2>&1 < /dev/null) &
  echo $! > "run/$name.pid"
}
start search "$ROOT" "$PY" tools/jasper_search_server_v2.py --port "$J" --device "${BMORAL_DEVICE:-cuda}"
start chat   "$ROOT" "$PY" tools/atlas_chat_server.py --port "$CHAT"
start app    "$ROOT/concept_maps/graph-ui" "$PY" serve.py "$UI"

for _ in $(seq 1 30); do curl -fs -o /dev/null "http://127.0.0.1:$UI/healthz" && break; sleep 1; done
curl -fs -o /dev/null "http://127.0.0.1:$UI/healthz" || { echo "the app did not start; see run/app.log" >&2; exit 1; }
echo "app:    http://localhost:$UI"
echo "search: loading (its progress is in run/search.log)"
