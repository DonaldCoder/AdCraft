"""Add agent_canvas_auto_mode_sessions table for persisted Auto Mode orchestration.

Revision ID: 20261209_05
Revises: 20261209_04
Create Date: 2026-12-09 16:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261209_05"
down_revision = "20261209_04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "agent_canvas_auto_mode_sessions" in inspector.get_table_names():
        return
    op.create_table(
        "agent_canvas_auto_mode_sessions",
        sa.Column("workflow_id", sa.Text(), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False, server_default="idle"),
        sa.Column("prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("product_entity_id", sa.Text(), nullable=True),
        sa.Column("aspect_ratio", sa.Text(), nullable=False, server_default="9:16"),
        sa.Column("duration", sa.Text(), nullable=False, server_default="15s"),
        sa.Column("style_strategy", sa.Text(), nullable=False, server_default="cinematic"),
        sa.Column("response_locale", sa.Text(), nullable=False, server_default="zh-CN"),
        sa.Column("current_milestone", sa.Text(), nullable=False, server_default="script"),
        sa.Column("completed_milestones_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("decision_log_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("failed_node_id", sa.Text(), nullable=True),
        sa.Column("export_id", sa.Text(), nullable=True),
        sa.Column("export_asset_id", sa.Text(), nullable=True),
        sa.Column("export_version_id", sa.Text(), nullable=True),
        sa.Column("export_url", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "status IN ('idle', 'running', 'paused', 'failed', 'completed')",
            name="ck_auto_mode_sessions_status",
        ),
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "agent_canvas_auto_mode_sessions" in inspector.get_table_names():
        op.drop_table("agent_canvas_auto_mode_sessions")
