"""Add metadata_json column to asset_entities for structured asset metadata.

Revision ID: 20261209_04
Revises: 20261209_03
Create Date: 2026-12-09 14:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261209_04"
down_revision = "20261209_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {col["name"] for col in inspector.get_columns("asset_entities")}
    if "metadata_json" not in columns:
        op.add_column(
            "asset_entities",
            sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {col["name"] for col in inspector.get_columns("asset_entities")}
    if "metadata_json" in columns:
        with op.batch_alter_table("asset_entities") as batch_op:
            batch_op.drop_column("metadata_json")
