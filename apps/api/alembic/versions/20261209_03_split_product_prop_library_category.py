"""Split product and prop library categories while preserving entity relations.

Revision ID: 20261209_03
Revises: 20261209_02
Create Date: 2026-12-09 10:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261209_03"
down_revision = "20261209_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"
    if is_sqlite:
        op.execute(sa.text("PRAGMA foreign_keys=OFF"))
    try:
        with op.batch_alter_table("asset_entities", recreate="always") as batch_op:
            batch_op.drop_constraint("ck_asset_entities_category", type_="check")
            batch_op.create_check_constraint(
                "ck_asset_entities_category",
                "library_category IN ('characters', 'scenes', 'products', 'props')",
            )
        op.execute(
            sa.text(
                "UPDATE asset_entities "
                "SET library_category = 'products' "
                "WHERE entity_type = 'product' AND library_category = 'props'"
            )
        )
    finally:
        if is_sqlite:
            op.execute(sa.text("PRAGMA foreign_keys=ON"))


def downgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"
    if is_sqlite:
        op.execute(sa.text("PRAGMA foreign_keys=OFF"))
    try:
        op.execute(
            sa.text(
                "UPDATE asset_entities "
                "SET library_category = 'props' "
                "WHERE library_category = 'products'"
            )
        )
        with op.batch_alter_table("asset_entities", recreate="always") as batch_op:
            batch_op.drop_constraint("ck_asset_entities_category", type_="check")
            batch_op.create_check_constraint(
                "ck_asset_entities_category",
                "library_category IN ('characters', 'scenes', 'props')",
            )
    finally:
        if is_sqlite:
            op.execute(sa.text("PRAGMA foreign_keys=ON"))
