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

## Configuration

- Provider API keys (LLM, image, video, music) are entered in the app's **API Space** page. They are not Replit secrets. Until keys are entered, the header shows "API not configured".
- Credential settings are only accepted from the loopback/proxied preview origin. The start script adds `https://$REPLIT_DEV_DOMAIN` to `LOCAL_SETTINGS_ALLOWED_ORIGINS`.
- The start script unsets `DATABASE_URL` for the API. Otherwise Alembic would migrate Replit's Postgres while the app reads SQLite.
- Optional Recommended Assets pack: extract to `runtime-data/api/assets/catalogs/recommended/v1.0.0/` (see README).

## Replit-specific deviations from upstream

- The package firewall blocks some pinned versions. Vite was bumped to 7.3.8 in both lockfiles. In the agent package, `tinypool` is overridden to 2.2.0 for vitest.
- `@earendil-works/pi-coding-agent@0.81.1` ships an npm-shrinkwrap that pins a blocked `cross-spawn@7.0.6`, which `overrides` cannot change. It is vendored as `apps/api/agent/vendor/earendil-works-pi-coding-agent-0.81.1.tgz` with only the shrinkwrap edited to `cross-spawn@7.1.2`. The agent Dockerfile copies `vendor/`.
- `apps/web/vite.config.ts` sets `server.allowedHosts: true` so the Replit preview proxy works.
- Upstream agent tests have pre-existing failures: 10 of 17 test files fail and `tsc` reports errors in `tests/`. These come from the tests being out of sync with the source, not from the setup.
