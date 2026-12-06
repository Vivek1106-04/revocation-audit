#!/usr/bin/env bash
# Start an isolated AnythingLLM server and document collector, bound to localhost.
# Usage: scripts/serve-anythingllm.sh <version> [port] [stub_port] [collector_port]
# The SQLite database path is fixed by the app, so all state lives in envs/anythingllm-<version>/server/storage.
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "usage: $0 <version> [port] [stub_port] [collector_port]" >&2
  exit 2
fi

VERSION="$1"
PORT="${2:-3001}"
STUB_PORT="${3:-9100}"
COLLECTOR_PORT="${4:-8888}"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/envs/anythingllm-$VERSION"
STORAGE="$APP/server/storage"

if [[ ! -d "$APP/server/node_modules" || ! -d "$APP/collector/node_modules" ]]; then
  echo "AnythingLLM $VERSION not installed in $APP" >&2
  exit 1
fi

mkdir -p "$STORAGE"
SECRETS="$STORAGE/secrets.env"
if [[ ! -s "$SECRETS" ]]; then
  {
    echo "JWT_SECRET=$(openssl rand -hex 32)"
    echo "SIG_KEY=$(openssl rand -hex 32)"
    echo "SIG_SALT=$(openssl rand -hex 32)"
  } > "$SECRETS"
fi

set -a
# shellcheck source=/dev/null
source "$SECRETS"
set +a
export NODE_ENV=production
export SERVER_PORT="$PORT"
export COLLECTOR_PORT
export STORAGE_DIR="$STORAGE"
export DISABLE_TELEMETRY=true
export LLM_PROVIDER=generic-openai
export GENERIC_OPEN_AI_BASE_PATH="http://127.0.0.1:$STUB_PORT/v1"
export GENERIC_OPEN_AI_MODEL_PREF=stub-echo
export GENERIC_OPEN_AI_MODEL_TOKEN_LIMIT=8192
export GENERIC_OPEN_AI_API_KEY=stub
export EMBEDDING_ENGINE=generic-openai
export EMBEDDING_BASE_PATH="http://127.0.0.1:$STUB_PORT/v1"
export EMBEDDING_MODEL_PREF=stub-embed
export EMBEDDING_MODEL_MAX_CHUNK_LENGTH=8192
export GENERIC_OPEN_AI_EMBEDDING_API_KEY=stub
export VECTOR_DB=lancedb
# The app listens on all interfaces; this keeps both processes on localhost.
export NODE_OPTIONS="--require $ROOT/scripts/bind-localhost.cjs"

cd "$APP/server"
if [[ ! -f "$STORAGE/anythingllm.db" ]]; then
  npx prisma generate --schema=./prisma/schema.prisma >/dev/null
  npx prisma migrate deploy --schema=./prisma/schema.prisma >/dev/null
fi

(cd "$APP/collector" && node index.js) &
COLLECTOR_PID=$!
trap 'kill "$COLLECTOR_PID" 2>/dev/null' EXIT

node index.js
