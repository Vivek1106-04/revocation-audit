#!/usr/bin/env bash
# Restart an instance started by serve-openwebui.sh and wait until it is healthy.
# Usage: scripts/restart-openwebui.sh <version> [port] [stub_port]
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "usage: $0 <version> [port] [stub_port]" >&2
  exit 2
fi

VERSION="$1"
PORT="${2:-8081}"
STUB_PORT="${3:-9100}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PATTERN="open-webui serve --host 127.0.0.1 --port $PORT"
HEALTH="http://127.0.0.1:$PORT/health"
START_TIMEOUT=300

pkill -f "$PATTERN" || true
while pgrep -f "$PATTERN" >/dev/null; do sleep 1; done

nohup "$ROOT/scripts/serve-openwebui.sh" "$VERSION" "$PORT" "$STUB_PORT" \
  >>"$ROOT/data/owui-$VERSION/server.log" 2>&1 &

for ((i = 0; i < START_TIMEOUT; i += 2)); do
  curl -sf "$HEALTH" >/dev/null && exit 0
  sleep 2
done
echo "Open WebUI $VERSION not healthy on port $PORT after ${START_TIMEOUT}s" >&2
exit 1
