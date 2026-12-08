#!/usr/bin/env bash
# Run published AdCraft on Replit (Reserved VM):
#   1. Restore runtime data (SQLite, media, API credential file) from App Storage.
#   2. Start the Agent Runtime (127.0.0.1:8765) and the API (127.0.0.1:8000).
#   3. Back up runtime data to App Storage every minute, and once more on shutdown.
#   4. Serve the built frontend and proxy /api and /media on 0.0.0.0:5000.
# Build first with scripts/build-replit.sh.
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
API_DIR="$ROOT/apps/api"
AGENT_DIR="$API_DIR/agent"
# Kept apart from the development data in runtime-data/api.
DATA_DIR="$ROOT/runtime-data/production-api"
ENV_FILE="$API_DIR/.env"
API_PORT="${ADCRAFT_API_PORT:-8000}"
AGENT_PORT="${ADCRAFT_AGENT_PORT:-8765}"
WEB_PORT="${PORT:-5000}"
SYNC=(python3 "$ROOT/deploy/replit/storage_sync.py" --data-dir "$DATA_DIR" --env-file "$ENV_FILE")

log() { printf '[AdCraft] %s\n' "$*"; }

# Outside a deployment, require an explicit storage prefix so a test run can never
# overwrite the published app's backup (and note that apps/api/.env gets replaced).
if [[ "${REPLIT_DEPLOYMENT:-}" != "1" && -z "${ADCRAFT_STORAGE_PREFIX:-}" ]]; then
  log "ERROR: not running in a deployment. Set ADCRAFT_STORAGE_PREFIX to a test prefix to run this locally."
  log "       Warning: a local run replaces apps/api/.env with the copy stored under that prefix."
  exit 1
fi

[[ -f "$ROOT/apps/web/dist/index.html" ]] || { log "ERROR: apps/web/dist is missing. Run scripts/build-replit.sh first."; exit 1; }

# Production credentials come only from App Storage (or a clean example file),
# never from a development .env that happened to be in the workspace.
rm -f "$ENV_FILE"
log "Restoring runtime data from App Storage..."
"${SYNC[@]}" restore
if [[ ! -f "$ENV_FILE" ]]; then
  cp "$API_DIR/.env.example" "$ENV_FILE"
  log "Created apps/api/.env from example."
fi
chmod 600 "$ENV_FILE"

export UV_PYTHON=python3.12
TOKEN="$(od -An -N32 -tx1 /dev/urandom | tr -d '[:space:]')"

# Origins allowed to send credential-settings requests. In a deployment REPLIT_DOMAINS
# lists the published domains; ADCRAFT_EXTRA_ALLOWED_ORIGINS can add custom ones
# (comma-separated, e.g. https://ads.example.com). The API additionally requires a
# loopback client, which deploy/replit/server.mjs reports only for the signed-in owner.
ALLOWED_ORIGINS=""
IFS=',' read -ra domains <<< "${REPLIT_DOMAINS:-}"
for domain in "${domains[@]}"; do
  [[ -n "$domain" ]] && ALLOWED_ORIGINS+="https://$domain,"
done
ALLOWED_ORIGINS+="${ADCRAFT_EXTRA_ALLOWED_ORIGINS:-}"
ALLOWED_ORIGINS="${ALLOWED_ORIGINS%,}"
log "Credential settings origins: ${ALLOWED_ORIGINS:-<loopback only>}"

pids=()
sync_pid=""
cleanup() {
  trap - EXIT INT TERM
  log "Shutting down..."
  for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done
  for pid in "${pids[@]}"; do wait "$pid" 2>/dev/null || true; done
  # Stop the backup daemon last so its final backup sees the stopped API's data.
  if [[ -n "$sync_pid" ]]; then kill -TERM "$sync_pid" 2>/dev/null || true; wait "$sync_pid" 2>/dev/null || true; fi
}
trap cleanup EXIT INT TERM

wait_for() {
  local name="$1" url="$2" header="${3:-}"
  for _ in $(seq 1 180); do
    if curl -fsS ${header:+-H "$header"} "$url" >/dev/null 2>&1; then log "$name is ready."; return 0; fi
    sleep 1
  done
  log "ERROR: $name did not become ready at $url"; return 1
}

log "Starting Agent Runtime on 127.0.0.1:$AGENT_PORT..."
(
  cd "$AGENT_DIR"
  exec env \
    NODE_ENV=production \
    AGENT_RUNTIME_HOST=127.0.0.1 \
    AGENT_RUNTIME_PORT="$AGENT_PORT" \
    AGENT_RUNTIME_PYTHON_BASE_URL="http://127.0.0.1:$API_PORT" \
    AGENT_RUNTIME_INTERNAL_TOKEN="$TOKEN" \
    node --import tsx src/main.ts
) > >(sed -u 's/^/[agent] /') 2>&1 &
pids+=($!)
wait_for "Agent Runtime" "http://127.0.0.1:$AGENT_PORT/internal/v1/health" "Authorization: Bearer $TOKEN"

log "Starting API on 127.0.0.1:$API_PORT..."
(
  cd "$API_DIR"
  # AdCraft uses SQLite under MEDIA_DATA_DIR; Alembic would prefer DATABASE_URL if set.
  exec env -u DATABASE_URL \
    MEDIA_DATA_DIR="$DATA_DIR" \
    FFMPEG_PATH="$(command -v ffmpeg)" \
    FFPROBE_PATH="$(command -v ffprobe)" \
    LOCAL_SETTINGS_ALLOWED_ORIGINS="$ALLOWED_ORIGINS" \
    AGENT_RUNTIME_BASE_URL="http://127.0.0.1:$AGENT_PORT" \
    AGENT_RUNTIME_INTERNAL_TOKEN="$TOKEN" \
    uv run --frozen --no-sync uvicorn main:app --host 127.0.0.1 --port "$API_PORT" \
      --proxy-headers --forwarded-allow-ips 127.0.0.1
) > >(sed -u 's/^/[api] /') 2>&1 &
pids+=($!)
wait_for "API" "http://127.0.0.1:$API_PORT/api/v2/health"

"${SYNC[@]}" daemon --interval "${ADCRAFT_BACKUP_INTERVAL_SECONDS:-60}" &
sync_pid=$!

log "Starting web server on 0.0.0.0:$WEB_PORT..."
PORT="$WEB_PORT" API_PORT="$API_PORT" node "$ROOT/deploy/replit/server.mjs" &
pids+=($!)

# Exit (and let the platform restart us) if any service dies.
wait -n "${pids[@]}" "$sync_pid"
log "A service exited unexpectedly."
exit 1
