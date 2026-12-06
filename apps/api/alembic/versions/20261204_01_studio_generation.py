"""studio m4: capability registry, generation jobs, provider attempts, budget reservations, cost ledger

Revision ID: 20261204_01
Revises: 20261203_01
"""

from __future__ import annotations

import app.studio.models as m
from alembic import op
from app.studio.db import install_guards

revision = "20261204_01"
down_revision = "20261203_01"
branch_labels = None
depends_on = None

TABLES = ("studio_capabilities", "studio_generation_jobs", "studio_submission_intents", "studio_provider_attempts", "studio_provider_tasks",
          "studio_provider_events", "studio_generation_records", "studio_budget_reservations", "studio_cost_ledger")
IMMUTABLE = {
    "studio_provider_attempts": ("job_id", "attempt_no", "provider_id", "provider_request_id", "provider_job_id", "outcome", "request_hash",
                                 "response_summary_json", "error_code", "via", "submitted_at"),
    "studio_generation_records": ("workspace_id", "job_id", "operation_type", "provider_id", "model_id", "model_version", "prompt_hash", "params_json",
                                  "references_json", "estimated_fen", "actual_fen", "cost_basis", "duration_ms", "output_storage_key", "output_hash",
                                  "output_info_json", "status", "error_code"),
}
APPEND_ONLY = ("studio_cost_ledger",)


def upgrade() -> None:
    bind = op.get_bind()
    for name in TABLES:
        m.Base.metadata.tables[name].create(bind)
    install_guards(bind, immutable=IMMUTABLE, append_only=APPEND_ONLY)


def downgrade() -> None:
    for table in (*IMMUTABLE, *APPEND_ONLY):
        for suffix in ("immutable", "nodelete", "noupdate"):
            op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_{suffix}")
    for name in reversed(TABLES):
        op.drop_table(name)
