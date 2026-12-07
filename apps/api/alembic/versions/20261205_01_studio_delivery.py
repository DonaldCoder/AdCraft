"""studio m5: QA runs, annotations, reworks, shot selections, EDL, deliveries

Revision ID: 20261205_01
Revises: 20261204_01
"""

from __future__ import annotations

import app.studio.models as m
from alembic import op
from app.studio.db import install_guards

revision = "20261205_01"
down_revision = "20261204_01"
branch_labels = None
depends_on = None

TABLES = ("studio_qa_runs", "studio_qa_annotations", "studio_reworks", "studio_shot_selections", "studio_edls", "studio_deliveries")
IMMUTABLE = {
    "studio_qa_runs": ("workspace_id", "campaign_id", "shot_id", "generation_record_id", "round_no", "parent_qa_run_id", "derived_from_json",
                       "media_key", "media_hash", "spec_json", "spec_hash", "checks_json", "frames_json", "created_by"),
    "studio_reworks": ("workspace_id", "campaign_id", "shot_id", "qa_run_id", "round_no", "kind", "auto", "parent_task_id", "revision_reason",
                       "affected_json", "created_by"),
    "studio_deliveries": ("workspace_id", "campaign_id", "edl_id", "output_key", "final_hash", "size_bytes", "probe_json", "label_gate_json",
                          "manifest_json", "manifest_hash", "created_by"),
}
APPEND_ONLY = ("studio_qa_annotations", "studio_shot_selections", "studio_edls")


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
