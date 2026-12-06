#!/usr/bin/env bash
# Restart an instance started by serve-librechat.sh (backend and MongoDB) and wait until it is healthy.
# Usage: scripts/restart-librechat.sh <version> [port] [stub_port] [mongo_port]
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "usage: $0 <version> [port] [stub_port] [mongo_port]" >&2
  exit 2
fi

VERSION="$1"
PORT="${2:-3080}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA="$ROOT/data/librechat-$VERSION"
HEALTH="http://127.0.0.1:$PORT/health"
START_TIMEOUT=300

# Stopping the backend ends serve-librechat.sh, which then stops its MongoDB.
BACKEND_PID="$(lsof -ti "tcp:$PORT" -sTCP:LISTEN || true)"
if [[ -n "$BACKEND_PID" ]]; then
  kill $BACKEND_PID
fi
while pgrep -f "mongod --dbpath $DATA/mongo" >/dev/null; do sleep 1; done

nohup "$ROOT/scripts/serve-librechat.sh" "$@" >>"$DATA/logs/server.log" 2>&1 &

for ((i = 0; i < START_TIMEOUT; i += 2)); do
  curl -sf "$HEALTH" >/dev/null && exit 0
  sleep 2
done
echo "LibreChat $VERSION not healthy on port $PORT after ${START_TIMEOUT}s" >&2
exit 1
