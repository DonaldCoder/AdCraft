"""Studio asset production subsystem v2 (Sections 5.1-5.7): unified lifecycle, WorkOrder fields, Prompt Runtime, ArtworkManifest, and reuse metadata.

Revision ID: 20261209_01
Revises: 20261208_02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from app.studio import domain as d
from app.studio.db import install_guards

revision = "20261209_01"
down_revision = "20261208_02"
branch_labels = None
depends_on = None

IMMUTABLE = {
    "studio_asset_versions": (
        "asset_id",
        "version_no",
        "content_hash",
        "manifest_json",
        "source_type",
        "source_ref",
        "parent_refs_json",
        "created_by",
    ),
}
APPEND_ONLY: tuple[str, ...] = ()


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ",".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    # 1. studio_assets: add semantic_role, brand, sku, scene_occupancy & allow POPULATED_SCENE
    with op.batch_alter_table("studio_assets", recreate="always") as batch:
        batch.add_column(sa.Column("semantic_role", sa.Text(), nullable=True))
        batch.add_column(sa.Column("brand", sa.Text(), nullable=True))
        batch.add_column(sa.Column("sku", sa.Text(), nullable=True))
        batch.add_column(sa.Column("scene_occupancy", sa.Text(), nullable=False, server_default="UNSPECIFIED"))
        batch.drop_constraint("ck_studio_asset_type", type_="check")
        batch.create_check_constraint("ck_studio_asset_type", _in("asset_type", d.ASSET_TYPES))
        batch.create_check_constraint("ck_studio_asset_scene_occupancy", _in("scene_occupancy", d.SCENE_OCCUPANCIES))

    # 2. studio_asset_versions: add validation_report_json, quality_score, source_trust & expand lifecycle statuses
    with op.batch_alter_table("studio_asset_versions", recreate="always") as batch:
        batch.add_column(sa.Column("validation_report_json", sa.Text(), nullable=False, server_default="{}"))
        batch.add_column(sa.Column("quality_score", sa.Float(), nullable=True))
        batch.add_column(sa.Column("source_trust", sa.Float(), nullable=False, server_default="0.8"))
        batch.drop_constraint("ck_studio_version_status", type_="check")
        batch.create_check_constraint("ck_studio_version_status", _in("status", d.VERSION_STATUSES))

    # Re-install immutability triggers on studio_asset_versions after SQLite table recreation
    install_guards(op.get_bind(), immutable=IMMUTABLE)

    # 3. studio_asset_work_orders: migrate any legacy rows to new canonical names, add 5.1 columns & update CHECKs
    conn = op.get_bind()
    conn.execute(sa.text("UPDATE studio_asset_work_orders SET operation = 'UPDATE' WHERE operation = 'REVISE'"))
    conn.execute(sa.text("UPDATE studio_asset_work_orders SET operation = 'ADD_PANELS' WHERE operation = 'EXTRA_ANGLE'"))
    conn.execute(sa.text("UPDATE studio_asset_work_orders SET operation = 'REGENERATE_SELECTED_PANELS' WHERE operation = 'PATCH_PANELS'"))
    conn.execute(sa.text("UPDATE studio_asset_work_orders SET status = 'REQUESTED' WHERE status = 'PLANNED'"))
    conn.execute(sa.text("UPDATE studio_asset_work_orders SET status = 'REUSE_CHECK' WHERE status = 'REUSE_CHECKED'"))
    conn.execute(sa.text("UPDATE studio_asset_work_orders SET status = 'GENERATION_QUEUED' WHERE status = 'READY'"))
    conn.execute(sa.text("UPDATE studio_asset_work_orders SET status = 'READY_FOR_APPROVAL' WHERE status = 'COMPLETED'"))
    conn.execute(sa.text("UPDATE studio_asset_work_orders SET review_policy = 'REVIEW_REQUIRED' WHERE review_policy = 'HUMAN'"))

    with op.batch_alter_table("studio_asset_work_orders", recreate="always") as batch:
        batch.add_column(sa.Column("input_refs_json", sa.Text(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("generation_profile_id", sa.Text(), nullable=True))
        batch.add_column(sa.Column("acceptance_policy_id", sa.Text(), nullable=True))
        batch.add_column(sa.Column("budget_reservation_json", sa.Text(), nullable=True))
        batch.add_column(sa.Column("depends_on_json", sa.Text(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("specialist_agent", sa.Text(), nullable=True))
        batch.drop_constraint("ck_studio_wo_status", type_="check")
        batch.drop_constraint("ck_studio_wo_operation", type_="check")
        batch.create_check_constraint("ck_studio_wo_status", _in("status", d.WORK_ORDER_STATUSES))
        batch.create_check_constraint("ck_studio_wo_operation", _in("operation", d.WORK_ORDER_OPERATIONS))
        batch.create_check_constraint("ck_studio_wo_review_policy", _in("review_policy", d.PROMPT_REVIEW_POLICIES))

    # 4. studio_prompt_artifacts: add Prompt Runtime & Review Policy columns (no table recreation, triggers preserved)
    op.add_column("studio_prompt_artifacts", sa.Column("body_storage_key", sa.Text(), nullable=True))
    op.add_column("studio_prompt_artifacts", sa.Column("context_hash", sa.Text(), nullable=True))
    op.add_column("studio_prompt_artifacts", sa.Column("review_policy", sa.Text(), nullable=False, server_default="REVIEW_REQUIRED"))
    op.add_column("studio_prompt_artifacts", sa.Column("policy_decision_json", sa.Text(), nullable=True))

    # 5. studio_artwork_manifests: 5.5 Artwork Manifest table
    op.create_table(
        "studio_artwork_manifests",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.Column("workspace_id", sa.Text(), nullable=False),
        sa.Column("asset_version_id", sa.Text(), nullable=False),
        sa.Column("label_source", sa.Text(), nullable=False, server_default="L0"),
        sa.Column("key_texts_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("logos_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("barcodes_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("regions_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("source_fact_grade", sa.Text(), nullable=False, server_default="L0_OFFICIAL"),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["studio_workspaces.id"]),
        sa.ForeignKeyConstraint(["asset_version_id"], ["studio_asset_versions.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("asset_version_id", name="uq_studio_artwork_manifest_version"),
        sa.CheckConstraint(_in("source_fact_grade", d.SOURCE_FACT_GRADES), name="ck_studio_artwork_fact_grade"),
    )


def downgrade() -> None:
    op.drop_table("studio_artwork_manifests")
    op.drop_column("studio_prompt_artifacts", "policy_decision_json")
    op.drop_column("studio_prompt_artifacts", "review_policy")
    op.drop_column("studio_prompt_artifacts", "context_hash")
    op.drop_column("studio_prompt_artifacts", "body_storage_key")
