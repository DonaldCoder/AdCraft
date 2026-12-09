"""Drop any leftover Studio tables and triggers from existing SQLite databases.

Revision ID: 20261209_02
Revises: 20261209_01
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261209_02"
down_revision = "20261209_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return

    triggers = bind.execute(
        sa.text(
            "SELECT name FROM sqlite_master "
            "WHERE type='trigger' AND tbl_name LIKE 'studio_%'"
        )
    ).fetchall()
    for (trigger_name,) in triggers:
        bind.execute(sa.text(f'DROP TRIGGER IF EXISTS "{trigger_name}"'))

    remaining = [
        row[0]
        for row in bind.execute(
            sa.text(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name LIKE 'studio_%'"
            )
        ).fetchall()
    ]
    # Drop in passes so child tables are removed before parent tables under FK enforcement.
    while remaining:
        next_remaining: list[str] = []
        progressed = False
        for table_name in remaining:
            try:
                bind.execute(sa.text(f'DROP TABLE IF EXISTS "{table_name}"'))
                progressed = True
            except Exception:
                next_remaining.append(table_name)
        if not progressed:
            break
        remaining = next_remaining


def downgrade() -> None:
    pass
