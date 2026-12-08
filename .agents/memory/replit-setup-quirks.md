---
name: Replit setup quirks
description: Non-obvious environment issues hit when getting AdCraft running on Replit
---

- Replit's package firewall blocks `cross-spawn@7.0.6`. pi-coding-agent 0.x ships an npm-shrinkwrap pinning it, and npm `overrides` cannot change shrinkwrapped deps. The runtime never imported pi-coding-agent, so it was dropped instead of vendored or upgraded.
  **Why:** a vendored repack cost ~4.9 MB in git; upgrading to 1.x would force pi-ai/pi-agent-core to 1.x and break the local pi-ai patch.
  **How to apply:** keep pi-ai/pi-agent-core at 0.81.1 with the patch. If pi-* is ever upgraded, 1.x has no shrinkwrap (overrides work) and the pi-ai patch must be re-checked.
- Agent `npm install` with vitest 4 crashes npm (`Cannot read properties of null (reading 'edgesOut')`), so the agent stays on vitest 3 with a tinypool 2 override.
- Replit injects `DATABASE_URL` (Postgres). AdCraft's `alembic/env.py` prefers it, but the app itself uses SQLite, so it must be unset for the API process.
  **Why:** otherwise schema bootstrap fails with `v2_persistence_schema_failed` because psycopg2 is missing and the target DB is wrong.
- uv uses `UV_PROJECT_ENVIRONMENT=.pythonlibs` (no `.venv`), and `apps/api/.python-version` says 3.10, which is not available. Set `UV_PYTHON=python3.12`.
