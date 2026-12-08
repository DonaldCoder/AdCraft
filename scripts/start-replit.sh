#!/usr/bin/env bash
# Start AdCraft on Replit: Agent Runtime (8765) + API (8000) in the background,
# and the Vite web frontend in the foreground on port 5000 (the preview port).
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
API_DIR="$ROOT/apps/api"
AGENT_DIR="$API_DIR/agent"
WEB_DIR="$ROOT/apps/web"
DATA_DIR="$ROOT/runtime-data/api"
API_PORT=8000
AGENT_PORT=8765
WEB_PORT=5000

log() { printf '[AdCraft] %s\n' "$*"; }

# Local config files (gitignored). Provider API keys are entered in the app's API Space.
for dir in "$API_DIR" "$WEB_DIR"; do
  [[ -f "$dir/.env" ]] || { cp "$dir/.env.example" "$dir/.env"; chmod 600 "$dir/.env"; log "Created ${dir#"$ROOT/"}/.env from example."; }
done
mkdir -p "$DATA_DIR"

(cd "$API_DIR" && uv sync --frozen --quiet)

# Internal token shared only between the API and the Agent Runtime; regenerated each start.
TOKEN="$(od -An -N32 -tx1 /dev/urandom | tr -d '[:space:]')"

ALLOWED_ORIGINS="http://127.0.0.1:$WEB_PORT,http://localhost:$WEB_PORT"
if [[ -n "${REPLIT_DEV_DOMAIN:-}" ]]; then
  ALLOWED_ORIGINS="https://$REPLIT_DEV_DOMAIN,$ALLOWED_ORIGINS"
fi

pids=()
cleanup() {
  for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

wait_for() {
  local name="$1" url="$2" header="${3:-}"
  for _ in $(seq 1 120); do
    if curl -fsS ${header:+-H "$header"} "$url" >/dev/null 2>&1; then log "$name is ready."; return 0; fi
    sleep 1
  done
  log "ERROR: $name did not become ready at $url"; return 1
}

log "Starting Agent Runtime on 127.0.0.1:$AGENT_PORT..."
(
  cd "$AGENT_DIR"
  exec env \
    AGENT_RUNTIME_HOST=127.0.0.1 \
    AGENT_RUNTIME_PORT="$AGENT_PORT" \
    AGENT_RUNTIME_PYTHON_BASE_URL="http://127.0.0.1:$API_PORT" \
    AGENT_RUNTIME_INTERNAL_TOKEN="$TOKEN" \
    node --import tsx src/main.ts
) 2>&1 | sed -u 's/^/[agent] /' &
pids+=($!)
wait_for "Agent Runtime" "http://127.0.0.1:$AGENT_PORT/internal/v1/health" "Authorization: Bearer $TOKEN"

log "Starting API on 127.0.0.1:$API_PORT..."
(
  cd "$API_DIR"
  # AdCraft stores its data in SQLite under MEDIA_DATA_DIR. Its Alembic env prefers
  # DATABASE_URL when set, so drop the Replit-provided Postgres URL to keep them in sync.
  # Disable uvicorn proxy-headers in dev: Replit's preview proxy forwards an internal
  # 10.x X-Forwarded-For IP through Vite, which would overwrite client.host and fail the
  # loopback check on API Space routes. Origin is still checked against LOCAL_SETTINGS_ALLOWED_ORIGINS.
  exec env -u DATABASE_URL \
    MEDIA_DATA_DIR="$DATA_DIR" \
    FFMPEG_PATH="$(command -v ffmpeg)" \
    FFPROBE_PATH="$(command -v ffprobe)" \
    LOCAL_SETTINGS_ALLOWED_ORIGINS="$ALLOWED_ORIGINS" \
    AGENT_RUNTIME_BASE_URL="http://127.0.0.1:$AGENT_PORT" \
    AGENT_RUNTIME_INTERNAL_TOKEN="$TOKEN" \
    uv run --frozen --no-sync uvicorn main:app --host 127.0.0.1 --port "$API_PORT" --no-proxy-headers
) 2>&1 | sed -u 's/^/[api] /' &
pids+=($!)
wait_for "API" "http://127.0.0.1:$API_PORT/api/v2/health"

log "Starting web frontend on 0.0.0.0:$WEB_PORT..."
cd "$WEB_DIR"
BACKEND_ORIGIN="http://127.0.0.1:$API_PORT" npx vite --host 0.0.0.0 --port "$WEB_PORT"
