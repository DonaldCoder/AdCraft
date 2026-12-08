---
name: Replit setup quirks
description: Non-obvious environment issues hit when getting AdCraft running on Replit
---

- Replit's package firewall blocks `cross-spawn@7.0.6`. pi-coding-agent 0.x ships an npm-shrinkwrap pinning it, and npm `overrides` cannot change shrinkwrapped deps. The runtime never imported pi-coding-agent, so it was dropped instead of vendored or upgraded.
  **Why:** a vendored repack cost ~4.9 MB in git; upgrading to 1.x would force pi-ai/pi-agent-core to 1.x and break the local pi-ai patch.
  **How to apply:** keep pi-ai/pi-agent-core at 0.81.1 with the patch. If pi-* is ever upgraded, 1.x has no shrinkwrap (overrides work) and the pi-ai patch must be re-checked.
- Agent `npm install` with vitest 4 crashes npm (`Cannot read properties of null (reading 'edgesOut')`), so the agent stays on vitest 3 with a tinypool 2 override.
- Replit injects `DATABASE_URL` (Postgres). AdCraft's CLI `alembic` reads `DATABASE_URL` when no programmatic URL is passed, while the app itself uses SQLite (`upgrade_v2_schema` now passes the SQLite URL via `config.attributes`).
- uv uses `UV_PROJECT_ENVIRONMENT=.pythonlibs` (no `.venv`).
- Published Replit apps lose their filesystem on redeploy. AdCraft keeps SQLite, media, and the API's `.env` (where API Space writes provider keys) alive by mirroring them to App Storage, not by moving to Postgres.
  **Why:** the app is SQLite-only and API Space persists keys to `apps/api/.env`, which a migration would not cover.
  **How to apply:** any new on-disk state in production must live under the mirrored data dir or be added to the sync tool.
- App Storage can be reached with only the Python stdlib: GET sidecar `127.0.0.1:1106/credential`, exchange at `/token` (STS JSON body, audience "replit"), then call the GCS JSON API with the bearer token. No SDK needed.
- Published-site owner gate: the web server never decides which API routes are owner-only. It reports a loopback client to the API only for the signed-in owner, and the API's own loopback policy does the rest.
  **Why:** a route list in the proxy missed real API Space routes and could be bypassed with percent-encoded paths.
  **How to apply:** to make a new API route owner-only, guard it with the API's local-access policy; don't add path rules to the proxy.
- In development, uvicorn must run with `--no-proxy-headers`.
  **Why:** uvicorn trusts `127.0.0.1` by default, so Replit's preview proxy `X-Forwarded-For` (internal `10.x` IP) forwarded through Vite overwrites `request.client.host` and trips the loopback check on API Space routes with `403`.
  **How to apply:** keep `--no-proxy-headers` in the dev start script (origin allowlist still guards requests); keep `--proxy-headers --forwarded-allow-ips 127.0.0.1` in production where `server.mjs` explicitly sets `X-Forwarded-For`.
