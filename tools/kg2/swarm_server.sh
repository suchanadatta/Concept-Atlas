#!/usr/bin/env bash
# The opencode server the concept-map swarm talks to.
#
#   swarm_server.sh start|stop|status
#
# opencode v2 sends every `opencode run` through a background service, and that
# service starts all of the user's MCP servers (~20 processes, ~1.4 GB) for
# every new working directory and keeps them. A swarm of 65 workers, each in
# its own folder, would exhaust the machine and crowd the user's own sessions.
# This server is the swarm's own: a config home with no MCP servers
# ($KG/xdg-config, written by setup_opencode.py; mode 600 because it holds API
# keys), its own data folder, and a password the workers read from a file.
# $KG/server.env, if present, holds extra environment for the server.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
KG="${BMORAL_KG2:-$REPO-kg2}"
if [ -f "$KG/server.env" ]; then set -a; . "$KG/server.env"; set +a; fi
PORT="${KG_PORT:-4799}"
DATA="${KG_XDG_DATA:-$KG/opencode-data}"      # worker sessions: many GB over a full run
OPENCODE="${OPENCODE:-$(command -v opencode || echo "$HOME/.opencode/bin/opencode")}"
PIDF=$KG/opencode-server.pid
case "${1:-status}" in
  start)
    if [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null; then echo "already running: $(cat "$PIDF")"; exit 0; fi
    [ -s "$KG/.server-pass" ] || (umask 077; python3 -I -c "import secrets; print(secrets.token_urlsafe(24))" > "$KG/.server-pass")
    [ -s "$KG/xdg-config/opencode/opencode.json" ] || { echo "no $KG/xdg-config/opencode/opencode.json: run tools/kg2/setup_opencode.py first" >&2; exit 1; }
    cd "$KG"
    XDG_CONFIG_HOME="$KG/xdg-config" XDG_DATA_HOME="$DATA" \
    OPENCODE_SERVER_PASSWORD="$(cat "$KG/.server-pass")" \
    OPENCODE_DISABLE_AUTOUPDATE=1 OPENCODE_DISABLE_FILEWATCHER=1 \
    OPENCODE_DISABLE_PROJECT_CONFIG=1 \
      setsid nohup "$OPENCODE" serve --hostname 127.0.0.1 --port $PORT \
      >> "$KG/opencode-server.log" 2>&1 < /dev/null &
    for i in $(seq 1 30); do
      pid=$(ss -ltnpH "sport = :$PORT" 2>/dev/null | grep -oE 'pid=[0-9]+' | head -1 | cut -d= -f2 || true)
      [ -n "${pid:-}" ] && { echo "$pid" > "$PIDF"; echo "started: pid $pid on :$PORT"; exit 0; }
      sleep 1
    done
    echo "server did not come up; see $KG/opencode-server.log" >&2; exit 1 ;;
  stop)
    [ -f "$PIDF" ] && kill "$(cat "$PIDF")" 2>/dev/null && echo "stopped $(cat "$PIDF")"; rm -f "$PIDF" ;;
  status)
    if [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null; then
      echo "running: pid $(cat "$PIDF"), $(ps --ppid "$(cat "$PIDF")" --no-headers | wc -l) child processes"
    else echo "not running"; fi ;;
esac
