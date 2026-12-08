---
name: Replit setup quirks
description: Non-obvious environment issues hit when getting AdCraft running on Replit
---

- Replit's package firewall blocks some pinned npm versions. The blocked transitive dep in the agent was `cross-spawn@7.0.6`, which comes from the **npm-shrinkwrap.json inside pi-coding-agent**. npm `overrides` cannot change a shrinkwrapped dep, so the package is vendored as a repacked tgz.
  **Why:** overrides silently fail; the install keeps fetching 7.0.6.
  **How to apply:** if pi-* packages are upgraded, check whether the new shrinkwrap still pins a blocked version; pi-coding-agent 1.8.0+ ships 7.1.2, which would remove the need for the vendored tgz.
- Agent `npm install` with vitest 4 crashes npm (`Cannot read properties of null (reading 'edgesOut')`), so the agent stays on vitest 3 with a tinypool 2 override.
- Replit injects `DATABASE_URL` (Postgres). AdCraft's `alembic/env.py` prefers it, but the app itself uses SQLite, so it must be unset for the API process.
  **Why:** otherwise schema bootstrap fails with `v2_persistence_schema_failed` because psycopg2 is missing and the target DB is wrong.
- uv uses `UV_PROJECT_ENVIRONMENT=.pythonlibs` (no `.venv`), and `apps/api/.python-version` says 3.10, which is not available. Set `UV_PYTHON=python3.12`.
