"""Add OBAC users and object ACL tables.

Revision ID: 20261208_02
Revises: 20261208_01
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261208_02"
down_revision = "20261208_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "obac_users",
        sa.Column("user_id", sa.Text(), primary_key=True),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("display_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    op.create_index("ix_obac_users_email", "obac_users", ["email"])

    op.create_table(
        "obac_object_acl",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("object_type", sa.Text(), nullable=False),
        sa.Column("object_id", sa.Text(), nullable=False),
        sa.Column("subject_user_id", sa.Text(), nullable=True),
        sa.Column("subject_email", sa.Text(), nullable=True),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("granted_by_user_id", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "object_type IN ('project', 'asset')",
            name="ck_obac_object_acl_object_type",
        ),
        sa.CheckConstraint(
            "role IN ('owner', 'editor', 'viewer')",
            name="ck_obac_object_acl_role",
        ),
        sa.CheckConstraint(
            "subject_user_id IS NOT NULL OR subject_email IS NOT NULL",
            name="ck_obac_object_acl_subject_present",
        ),
        sa.UniqueConstraint(
            "object_type",
            "object_id",
            "subject_user_id",
            name="uq_obac_acl_object_user",
        ),
        sa.UniqueConstraint(
            "object_type",
            "object_id",
            "subject_email",
            name="uq_obac_acl_object_email",
        ),
    )
    op.create_index("ix_obac_acl_object", "obac_object_acl", ["object_type", "object_id"])
    op.create_index(
        "ix_obac_acl_subject_user",
        "obac_object_acl",
        ["subject_user_id", "object_type"],
    )
    op.create_index(
        "ix_obac_acl_subject_email",
        "obac_object_acl",
        ["subject_email", "object_type"],
    )


def downgrade() -> None:
    op.drop_index("ix_obac_acl_subject_email", table_name="obac_object_acl")
    op.drop_index("ix_obac_acl_subject_user", table_name="obac_object_acl")
    op.drop_index("ix_obac_acl_object", table_name="obac_object_acl")
    op.drop_table("obac_object_acl")
    op.drop_index("ix_obac_users_email", table_name="obac_users")
    op.drop_table("obac_users")
