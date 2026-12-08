#!/usr/bin/env bash
# Build step for publishing AdCraft on Replit: install dependencies for all three
# services and build the web frontend into apps/web/dist.
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
log() { printf '[AdCraft build] %s\n' "$*"; }

log "Installing API dependencies..."
(cd "$ROOT/apps/api" && UV_PYTHON=python3.12 uv sync --frozen --no-dev --quiet)

log "Installing Agent Runtime dependencies..."
(cd "$ROOT/apps/api/agent" && npm ci --no-audit --no-fund)

log "Installing web dependencies and building the frontend..."
cd "$ROOT/apps/web"
npm ci --no-audit --no-fund
[[ -f .env ]] || cp .env.example .env
npm run build
log "Build complete."
