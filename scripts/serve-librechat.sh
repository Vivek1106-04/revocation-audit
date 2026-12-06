#!/usr/bin/env bash
# Start an isolated LibreChat backend and its MongoDB, bound to localhost.
# Usage: scripts/serve-librechat.sh <version> [port] [stub_port] [mongo_port]
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "usage: $0 <version> [port] [stub_port] [mongo_port]" >&2
  exit 2
fi

VERSION="$1"
PORT="${2:-3080}"
STUB_PORT="${3:-9100}"
MONGO_PORT="${4:-27018}"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/envs/librechat-$VERSION"
DATA="$ROOT/data/librechat-$VERSION"

if [[ ! -f "$APP/api/server/index.js" ]]; then
  echo "LibreChat $VERSION not installed in $APP" >&2
  exit 1
fi
if ! command -v mongod >/dev/null; then
  echo "mongod not found" >&2
  exit 1
fi

mkdir -p "$DATA/mongo" "$DATA/uploads" "$DATA/logs"
# The harness only uses the API; the server still needs a page to serve instead of the web client.
if [[ ! -f "$APP/client/dist/index.html" ]]; then
  mkdir -p "$APP/client/dist"
  echo '<!DOCTYPE html><title>LibreChat API</title>' > "$APP/client/dist/index.html"
fi
SECRETS="$DATA/secrets.env"
if [[ ! -s "$SECRETS" ]]; then
  {
    echo "CREDS_KEY=$(openssl rand -hex 32)"
    echo "CREDS_IV=$(openssl rand -hex 16)"
    echo "JWT_SECRET=$(openssl rand -hex 32)"
    echo "JWT_REFRESH_SECRET=$(openssl rand -hex 32)"
  } > "$SECRETS"
fi

# mongod on macOS cannot --fork, so run it as a child and stop it with the backend.
mongod --dbpath "$DATA/mongo" --bind_ip 127.0.0.1 --port "$MONGO_PORT" \
  --logpath "$DATA/logs/mongod.log" >/dev/null &
MONGO_PID=$!
trap 'kill "$MONGO_PID" 2>/dev/null' EXIT
for ((i = 0; i < 30; i++)); do
  nc -z 127.0.0.1 "$MONGO_PORT" 2>/dev/null && break
  sleep 1
done

set -a
# shellcheck source=/dev/null
source "$SECRETS"
set +a
export NODE_ENV=production
export HOST=127.0.0.1
export PORT
export MONGO_URI="mongodb://127.0.0.1:$MONGO_PORT/LibreChat"
export CONFIG_PATH="$ROOT/configs/librechat.yaml"
export STUB_BASE_URL="http://127.0.0.1:$STUB_PORT/v1"
export ALLOW_REGISTRATION=true
export ALLOW_UNVERIFIED_EMAIL_LOGIN=true
export ALLOW_EMAIL_LOGIN=true
export SEARCH=false
# The harness makes many fast logins and chats from one address; limits and bans would read as denials.
export BAN_VIOLATIONS=false
export LIMIT_CONCURRENT_MESSAGES=false
export LIMIT_MESSAGE_IP=false
export LIMIT_MESSAGE_USER=false
export LOGIN_MAX=10000
export REGISTER_MAX=10000
export NO_INDEX=true

cd "$APP"
node api/server/index.js
