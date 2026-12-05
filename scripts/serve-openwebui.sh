#!/usr/bin/env bash
# Start an isolated, offline Open WebUI instance bound to localhost.
# Usage: scripts/serve-openwebui.sh <version> [port] [stub_port]
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "usage: $0 <version> [port] [stub_port]" >&2
  exit 2
fi

VERSION="$1"
PORT="${2:-8081}"
STUB_PORT="${3:-9100}"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$ROOT/envs/owui-$VERSION"
DATA="$ROOT/data/owui-$VERSION"

if [[ ! -x "$VENV/bin/open-webui" ]]; then
  echo "open-webui $VERSION not installed in $VENV" >&2
  exit 1
fi

# Milvus Lite (VECTOR_DB=milvus) does not create its parent directory.
mkdir -p "$DATA/vector_db"
KEY_FILE="$DATA/.webui_secret_key"
if [[ ! -s "$KEY_FILE" ]]; then
  openssl rand -hex 32 > "$KEY_FILE"
fi

export DATA_DIR="$DATA"
export WEBUI_SECRET_KEY="$(cat "$KEY_FILE")"
export OFFLINE_MODE=true
export ENABLE_VERSION_UPDATE_CHECK=false
export ENABLE_OLLAMA_API=false
export ENABLE_OPENAI_API=true
export OPENAI_API_BASE_URL="http://127.0.0.1:$STUB_PORT/v1"
export OPENAI_API_KEY=stub
# Embeddings go to the stub so no local model is downloaded.
export RAG_EMBEDDING_ENGINE=openai
export RAG_EMBEDDING_MODEL=stub-embed
export RAG_OPENAI_API_BASE_URL="http://127.0.0.1:$STUB_PORT/v1"
export RAG_OPENAI_API_KEY=stub

exec "$VENV/bin/open-webui" serve --host 127.0.0.1 --port "$PORT"
