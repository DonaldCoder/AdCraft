"""studio rbac: allow VIEWER role in studio_workspace_members

Revision ID: 20261208_01
Revises: 20261205_01
"""

from __future__ import annotations

from alembic import op

revision = "20261208_01"
down_revision = "20261205_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("studio_workspace_members", recreate="always") as batch:
        batch.drop_constraint("ck_studio_member_role", type_="check")
        batch.create_check_constraint("ck_studio_member_role", "role IN ('OWNER','EDITOR','REVIEWER','VIEWER','SYSTEM')")


def downgrade() -> None:
    with op.batch_alter_table("studio_workspace_members", recreate="always") as batch:
        batch.drop_constraint("ck_studio_member_role", type_="check")
        batch.create_check_constraint("ck_studio_member_role", "role IN ('OWNER','EDITOR','REVIEWER','SYSTEM')")
