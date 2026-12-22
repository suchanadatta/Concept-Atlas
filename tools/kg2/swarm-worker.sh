#!/usr/bin/env bash
# Runs ONE swarm task through an OpenCode model. Called by swarm.sh; usable alone.
# usage: swarm-worker.sh <outfile> <task>
set -uo pipefail
export PATH="$HOME/.opencode/bin:$PATH"

out="$1"; task="$2"
model="${SWARM_MODEL:?set SWARM_MODEL to provider/model}"
dir="${SWARM_DIR:-$PWD}"
timeout_s="${SWARM_TIMEOUT:-600}"
agent="${SWARM_AGENT:-kg-worker}"

# A task may carry its own working directory and attachments, so one wave can
# give every worker its own folder and its own book:
#   @@dir=/abs/path@@   run in this directory instead of $SWARM_DIR
#   @@attach=/abs/path@@  pass the file with -f (repeatable); inlined into the
#                         first message, so a 1M-context model sees all of it
declare -a extra=()
msg="$task"
while [[ "$msg" =~ @@attach=([^@]+)@@ ]]; do
  extra+=(-f "${BASH_REMATCH[1]}"); msg="${msg/"${BASH_REMATCH[0]}"/}"
done
if [[ "$msg" =~ @@dir=([^@]+)@@ ]]; then
  dir="${BASH_REMATCH[1]}"; msg="${msg/"${BASH_REMATCH[0]}"/}"
fi
# workers run unattended: approve what the agent's own rules do not deny
extra+=(--auto)
# A dedicated server (SWARM_SERVER=http://host:port, password in the file
# SWARM_SERVER_PASS_FILE) keeps a big swarm off the user's own opencode service,
# which starts every configured MCP server for each new working directory.
if [ -n "${SWARM_SERVER:-}" ]; then
  extra+=(--server "$SWARM_SERVER")
  [ -n "${SWARM_SERVER_PASS_FILE:-}" ] && export OPENCODE_PASSWORD="$(cat "$SWARM_SERVER_PASS_FILE")"
fi

start=$(date +%s)
# Two early failures did no work and are retried after a random back-off:
#  - "database is locked": workers launched together race on opencode's
#    SQLite store (2026-10-03: 2 of 3 in one wave exited within a second);
#  - "Too many concurrent requests": the provider's concurrency cap (the provider
#    rejected a 5th concurrent worker after 85 s) — wait for a slot.
for attempt in 1 2 3 4 5 6; do
  t0=$(date +%s)
  # opencode v2 dropped --dir: run from inside the working directory instead
  raw=$(cd "$dir" && timeout "$timeout_s" opencode run \
          --agent "$agent" -m "$model" "${extra[@]}" "$msg" 2>&1)
  rc=$?
  [ $rc -eq 0 ] || [ $attempt -eq 6 ] || [ $(( $(date +%s) - t0 )) -ge 180 ] && break
  if printf '%s' "$raw" | grep -q 'database is locked'; then
    sleep $(( 3 + RANDOM % 10 ))
  elif printf '%s' "$raw" | grep -q 'Too many concurrent requests'; then
    sleep $(( 60 + RANDOM % 60 ))
  else
    break
  fi
done
elapsed=$(( $(date +%s) - start ))

# strip ANSI, drop opencode's "> agent · model" banner, trim blank edges
body=$(printf '%s\n' "$raw" \
       | sed 's/\x1b\[[0-9;]*m//g' \
       | sed '/^> .* · /d' \
       | sed -e :a -e '/./,$!d' -e :b -e '$!{N;bb}' -e 's/\n*$//')

status=ok
[ $rc -eq 124 ] && status="TIMEOUT after ${timeout_s}s"
[ $rc -ne 0 ] && [ $rc -ne 124 ] && status="FAILED rc=$rc"
# A provider error mid-stream (e.g. "Bad Gateway", 2026-10-03) can
# end the session with exit 0 and no output at all — that is not success.
[ "$status" = ok ] && [ -z "$body" ] && status="FAILED (exit 0, empty output — provider error?)"

{
  echo "# Task"
  printf '%s\n\n' "$task"
  echo "# Result"
  echo "model: $model | agent: $agent | dir: $dir | ${elapsed}s | status: $status"
  echo
  printf '%s\n' "$body"
} > "$out"

[ "$status" = ok ] || exit 1
