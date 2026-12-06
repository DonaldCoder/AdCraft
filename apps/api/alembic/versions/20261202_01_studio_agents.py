"""studio m2: agent registry, tasks/runs/DAG, artifacts, LLM gateway ledger, workflow runs

Revision ID: 20261202_01
Revises: 20261201_01
"""

from __future__ import annotations

from alembic import op

import app.studio.models as m  # noqa: E402

revision = "20261202_01"
down_revision = "20261201_01"
branch_labels = None
depends_on = None

TABLES = (
    "studio_agent_definitions", "studio_agent_bindings", "studio_artifacts", "studio_agent_tasks", "studio_agent_task_deps",
    "studio_agent_runs", "studio_llm_profiles", "studio_llm_calls", "studio_workflow_runs",
)
IMMUTABLE = {
    "studio_agent_definitions": ("agent_id", "version", "prompt_text", "prompt_hash", "input_schema_json", "output_schema_json",
                                 "produces_json", "tools_json", "permissions_json", "limits_json", "definition_hash"),
    "studio_artifacts": ("workspace_id", "campaign_id", "artifact_type", "schema_version", "content_json", "input_refs_json",
                         "content_hash", "task_id", "run_id", "created_by"),
}
APPEND_ONLY = ("studio_llm_calls",)


def upgrade() -> None:
    bind = op.get_bind()
    for name in TABLES:
        m.Base.metadata.tables[name].create(bind)
    for table, columns in IMMUTABLE.items():
        guard = " OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in columns)
        op.execute(f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE ON {table} WHEN {guard} BEGIN SELECT RAISE(ABORT, 'STUDIO_IMMUTABLE'); END")
        op.execute(f"CREATE TRIGGER trg_{table}_nodelete BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT, 'STUDIO_IMMUTABLE'); END")
    for table in APPEND_ONLY:
        op.execute(f"CREATE TRIGGER trg_{table}_noupdate BEFORE UPDATE ON {table} BEGIN SELECT RAISE(ABORT, 'STUDIO_APPEND_ONLY'); END")
        op.execute(f"CREATE TRIGGER trg_{table}_nodelete BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT, 'STUDIO_APPEND_ONLY'); END")


def downgrade() -> None:
    for table in (*IMMUTABLE, *APPEND_ONLY):
        for suffix in ("immutable", "nodelete", "noupdate"):
            op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_{suffix}")
    for name in reversed(TABLES):
        op.drop_table(name)
