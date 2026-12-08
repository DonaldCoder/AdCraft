# AdCraft on Replit

AdCraft is an agentic ad-video production platform (see README.md). It has three services:

- **Web**: Vite + React frontend in `apps/web`. It serves the preview on port 5000 and proxies `/api` and `/media` to the API.
- **API**: FastAPI backend in `apps/api` on 127.0.0.1:8000. It uses SQLite plus media files under `runtime-data/api`.
- **Agent Runtime**: Node sidecar in `apps/api/agent` on 127.0.0.1:8765. It is internal-only.

## Running

The `Start application` workflow runs `bash scripts/start-replit.sh`. That script:
1. Creates `apps/api/.env` and `apps/web/.env` from `.env.example` if they are missing. Both files are gitignored.
2. Generates a fresh internal Agent token on each start.
3. Starts the Agent Runtime and then the API, waiting for each health check.
4. Runs Vite on 0.0.0.0:5000.

Toolchains: Node 22 (required by the agent runtime), Python 3.12, uv. Python packages install into Replit's `.pythonlibs`. Use `UV_PYTHON=python3.12` with uv, because `apps/api/.python-version` pins 3.10.

Install dependencies: `cd apps/web && npm ci`, `cd apps/api/agent && npm ci`, and `cd apps/api && UV_PYTHON=python3.12 uv sync --frozen`.

## Publishing (Reserved VM)

`.replit` deploys to a Reserved VM: one always-on instance, which SQLite (single writer) and the long-running Agent Runtime need.

- **Build**: `scripts/build-replit.sh` installs dependencies for all three services and runs `npm run build` in `apps/web`.
- **Run**: `scripts/start-replit-production.sh` restores data, starts the Agent Runtime and API, starts the backup daemon, and runs `deploy/replit/server.mjs` on port 5000. That server serves `apps/web/dist` and proxies `/api` and `/media` (same cache and forwarding rules as `deploy/nginx.conf`).
- **Persistence**: a published app gets a fresh filesystem on each deploy. `deploy/replit/storage_sync.py` mirrors `runtime-data/production-api` (SQLite + media) and `apps/api/.env` (provider keys saved in API Space) to the App Storage bucket (`DEFAULT_OBJECT_STORAGE_BUCKET_ID`, prefix `adcraft/`). It restores before the API starts, backs up every 60s (`ADCRAFT_BACKUP_INTERVAL_SECONDS`), and runs a final backup on shutdown. A hard crash can lose up to one interval of changes. Production data is separate from development data in `runtime-data/api`.
- **Owner-only API Space**: the API already limits API Space routes (providers, credentials, model defaults changes, model-call records) to loopback clients. `server.mjs` reports `127.0.0.1` to the API only for browsers signed in at `/owner` with the `ADCRAFT_OWNER_PASSWORD` secret (cookie signed with `SESSION_SECRET`, valid 7 days); everyone else is reported as `192.0.2.1` and gets 403. uvicorn runs with `--proxy-headers --forwarded-allow-ips 127.0.0.1` so that value is used. If the secret is missing, nobody is the owner. The API's origin allowlist is set to the published domains from `REPLIT_DOMAINS`; add custom domains with `ADCRAFT_EXTRA_ALLOWED_ORIGINS` (comma-separated `https://…` origins).
- The rest of the app (projects, generation) is not gated. Anyone with the URL can run generations on the owner's keys, so publish with **Private** access unless the app should be public.
- Local test run (never touches the live backup): `ADCRAFT_STORAGE_PREFIX=test-prefix ADCRAFT_API_PORT=8100 ADCRAFT_AGENT_PORT=8865 PORT=5100 bash scripts/start-replit-production.sh`. It replaces `apps/api/.env`, so back that file up first.

## Configuration

- Provider API keys (LLM, image, video, music) are entered in the app's **API Space** page. They are not Replit secrets. Until keys are entered, the header shows "API not configured".
- Credential settings are only accepted from the loopback/proxied preview origin. The start script adds `https://$REPLIT_DEV_DOMAIN` to `LOCAL_SETTINGS_ALLOWED_ORIGINS`.
- The start script unsets `DATABASE_URL` for the API. Otherwise Alembic would migrate Replit's Postgres while the app reads SQLite.
- Optional Recommended Assets pack: extract to `runtime-data/api/assets/catalogs/recommended/v1.0.0/` (see README).

## Replit-specific deviations from upstream

- The package firewall blocks some pinned versions. Vite was bumped to 7.3.8 in both lockfiles. In the agent package, `tinypool` is overridden to 2.2.0 for vitest.
- `@earendil-works/pi-coding-agent` is not a dependency. The runtime only imports `pi-ai` and `pi-agent-core`. Version 0.81.1 of pi-coding-agent shrinkwraps a `cross-spawn@7.0.6` that the package firewall blocks, so do not add it back at a 0.x version.
- `apps/web/vite.config.ts` sets `server.allowedHosts: true` so the Replit preview proxy works.
- Upstream agent tests have pre-existing failures: 10 of 17 test files fail and `tsc` reports errors in `tests/`. These come from the tests being out of sync with the source, not from the setup.
