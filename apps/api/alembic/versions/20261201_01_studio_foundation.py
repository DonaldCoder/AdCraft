"""Studio foundation: workspaces, versioned assets, approvals, audit and outbox."""

from alembic import op
import sqlalchemy as sa

revision = "20261201_01"
down_revision = "20261113_01"
branch_labels = None
depends_on = None

IMMUTABLE = {
    "studio_asset_versions": ("asset_id", "version_no", "content_hash", "manifest_json", "source_type", "source_ref", "parent_refs_json", "created_by"),
    "studio_asset_panels": ("asset_version_id", "panel_code", "variant_no", "storage_key", "content_hash", "mime_type", "width", "height", "size_bytes"),
    "studio_prompt_artifacts": ("workspace_id", "body", "prompt_hash", "variables_json", "reference_versions_json", "compiler_version"),
    "studio_approval_decisions": ("approval_request_id", "decision", "reviewer_id", "artifact_version_id", "content_hash"),
    "studio_bible_versions": ("content_json", "content_hash", "version_no", "key", "bible_type"),
    "studio_brand_profile_versions": ("content_json", "content_hash", "version_no"),
}
APPEND_ONLY = ("studio_audit_log",)


def upgrade() -> None:
    op.create_table('studio_audit_log',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('workspace_id', sa.Text(), nullable=True),
    sa.Column('actor_id', sa.Text(), nullable=True),
    sa.Column('action', sa.Text(), nullable=False),
    sa.Column('subject_type', sa.Text(), nullable=False),
    sa.Column('subject_id', sa.Text(), nullable=False),
    sa.Column('detail_json', sa.Text(), nullable=False),
    sa.Column('occurred_at', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('studio_idempotency_keys',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('key', sa.Text(), nullable=False),
    sa.Column('request_hash', sa.Text(), nullable=False),
    sa.Column('response_json', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('workspace_id', 'key')
    )
    op.create_table('studio_outbox_events',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('workspace_id', sa.Text(), nullable=True),
    sa.Column('aggregate_type', sa.Text(), nullable=False),
    sa.Column('aggregate_id', sa.Text(), nullable=False),
    sa.Column('event_type', sa.Text(), nullable=False),
    sa.Column('payload_json', sa.Text(), nullable=False),
    sa.Column('occurred_at', sa.Text(), nullable=False),
    sa.Column('published_at', sa.Text(), nullable=True),
    sa.Column('publish_attempts', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_studio_outbox_unpublished', 'studio_outbox_events', ['published_at', 'id'], unique=False)
    op.create_table('studio_users',
    sa.Column('email', sa.Text(), nullable=False),
    sa.Column('display_name', sa.Text(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("kind IN ('HUMAN','SERVICE')", name='ck_studio_users_kind'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('email')
    )
    op.create_table('studio_workspaces',
    sa.Column('slug', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('slug')
    )
    op.create_table('studio_api_tokens',
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('token_hash', sa.Text(), nullable=False),
    sa.Column('revoked_at', sa.Text(), nullable=True),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['studio_users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('token_hash')
    )
    op.create_table('studio_approval_requests',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('campaign_id', sa.Text(), nullable=True),
    sa.Column('gate_code', sa.Text(), nullable=False),
    sa.Column('artifact_type', sa.Text(), nullable=False),
    sa.Column('artifact_id', sa.Text(), nullable=False),
    sa.Column('artifact_version_id', sa.Text(), nullable=False),
    sa.Column('content_hash', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('produced_by', sa.Text(), nullable=False),
    sa.Column('requested_by', sa.Text(), nullable=False),
    sa.Column('lock_on_approval', sa.Integer(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("gate_code IN ('G1','G2','G3','G4','RIGHTS','PRODUCT_FACT','CLAIM','ASSET_LOCK')", name='ck_studio_approval_gate'),
    sa.CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','CHANGES_REQUESTED','SUPERSEDED','REVOKED')", name='ck_studio_approval_status'),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_studio_approval_pending', 'studio_approval_requests', ['workspace_id', 'status'], unique=False)
    op.create_table('studio_asset_impact_analyses',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('asset_id', sa.Text(), nullable=False),
    sa.Column('old_version_id', sa.Text(), nullable=False),
    sa.Column('new_version_id', sa.Text(), nullable=False),
    sa.Column('affected_json', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('studio_bible_versions',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('campaign_id', sa.Text(), nullable=True),
    sa.Column('bible_type', sa.Text(), nullable=False),
    sa.Column('key', sa.Text(), nullable=False),
    sa.Column('version_no', sa.Integer(), nullable=False),
    sa.Column('content_json', sa.Text(), nullable=False),
    sa.Column('content_hash', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('created_by', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("bible_type IN ('CHARACTER','BACKGROUND','PRODUCT_VISUAL','WARDROBE','AUDIENCE','STYLE')", name='ck_studio_bible_type'),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'campaign_id', 'bible_type', 'key', 'version_no', name='uq_studio_bible')
    )
    op.create_table('studio_brand_profile_versions',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('version_no', sa.Integer(), nullable=False),
    sa.Column('content_json', sa.Text(), nullable=False),
    sa.Column('content_hash', sa.Text(), nullable=False),
    sa.Column('created_by', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'version_no', name='uq_studio_brand_version')
    )
    op.create_table('studio_campaigns',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('brief_json', sa.Text(), nullable=False),
    sa.Column('brief_hash', sa.Text(), nullable=False),
    sa.Column('canvas_workflow_id', sa.Text(), nullable=True),
    sa.Column('brand_profile_version_id', sa.Text(), nullable=True),
    sa.Column('budget_limit_fen', sa.Integer(), nullable=False),
    sa.Column('currency', sa.Text(), nullable=False),
    sa.Column('created_by', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint('budget_limit_fen >= 0', name='ck_studio_campaign_budget'),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_studio_campaigns_ws', 'studio_campaigns', ['workspace_id', 'created_at'], unique=False)
    op.create_table('studio_prompt_artifacts',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('work_order_id', sa.Text(), nullable=True),
    sa.Column('template_id', sa.Text(), nullable=False),
    sa.Column('template_version', sa.Integer(), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('prompt_hash', sa.Text(), nullable=False),
    sa.Column('variables_json', sa.Text(), nullable=False),
    sa.Column('reference_versions_json', sa.Text(), nullable=False),
    sa.Column('compiler_version', sa.Text(), nullable=False),
    sa.Column('parent_prompt_id', sa.Text(), nullable=True),
    sa.Column('created_by', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'prompt_hash', name='uq_studio_prompt_hash')
    )
    op.create_table('studio_uploads',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('campaign_id', sa.Text(), nullable=True),
    sa.Column('filename', sa.Text(), nullable=False),
    sa.Column('declared_mime', sa.Text(), nullable=False),
    sa.Column('declared_size', sa.Integer(), nullable=False),
    sa.Column('purpose', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('storage_key', sa.Text(), nullable=False),
    sa.Column('content_hash', sa.Text(), nullable=True),
    sa.Column('detail_json', sa.Text(), nullable=False),
    sa.Column('error_code', sa.Text(), nullable=True),
    sa.Column('created_by', sa.Text(), nullable=False),
    sa.Column('expires_at', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("status IN ('INITIATED','UPLOADED','INGESTED','QUARANTINED','EXPIRED')", name='ck_studio_upload_status'),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('studio_workspace_members',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Text(), nullable=False),
    sa.Column('role', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("role IN ('OWNER','EDITOR','REVIEWER','SYSTEM')", name='ck_studio_member_role'),
    sa.ForeignKeyConstraint(['user_id'], ['studio_users.id'], ),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'user_id', name='uq_studio_member')
    )
    op.create_table('studio_approval_decisions',
    sa.Column('approval_request_id', sa.Text(), nullable=False),
    sa.Column('decision', sa.Text(), nullable=False),
    sa.Column('reviewer_id', sa.Text(), nullable=False),
    sa.Column('artifact_version_id', sa.Text(), nullable=False),
    sa.Column('content_hash', sa.Text(), nullable=False),
    sa.Column('comment', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("decision IN ('APPROVED','REJECTED','CHANGES_REQUESTED')", name='ck_studio_decision_value'),
    sa.ForeignKeyConstraint(['approval_request_id'], ['studio_approval_requests.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('approval_request_id', name='uq_studio_one_decision')
    )
    op.create_table('studio_assets',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('campaign_id', sa.Text(), nullable=True),
    sa.Column('asset_code', sa.Text(), nullable=False),
    sa.Column('asset_type', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('logical_key', sa.Text(), nullable=False),
    sa.Column('parent_asset_id', sa.Text(), nullable=True),
    sa.Column('current_version_id', sa.Text(), nullable=True),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('attributes_json', sa.Text(), nullable=False),
    sa.Column('created_by', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("asset_type IN ('PERSONA_MASTER','CHARACTER_SHEET','EXTRA_ANGLE','BACKGROUND','ANCHOR_MAP','PRODUCT_VISUAL','BRAND_ASSET','REFERENCE_UPLOAD')", name='ck_studio_asset_type'),
    sa.ForeignKeyConstraint(['campaign_id'], ['studio_campaigns.id'], ),
    sa.ForeignKeyConstraint(['parent_asset_id'], ['studio_assets.id'], ),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'asset_code', name='uq_studio_asset_code')
    )
    op.create_index('ix_studio_assets_ws_type', 'studio_assets', ['workspace_id', 'asset_type'], unique=False)
    op.create_table('studio_prompt_reviews',
    sa.Column('prompt_artifact_id', sa.Text(), nullable=False),
    sa.Column('prompt_hash', sa.Text(), nullable=False),
    sa.Column('decision', sa.Text(), nullable=False),
    sa.Column('reviewer_id', sa.Text(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("decision IN ('APPROVED','REJECTED','CHANGES_REQUESTED')", name='ck_studio_prompt_decision'),
    sa.ForeignKeyConstraint(['prompt_artifact_id'], ['studio_prompt_artifacts.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('prompt_artifact_id', 'reviewer_id', name='uq_studio_prompt_review')
    )
    op.create_table('studio_asset_versions',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('asset_id', sa.Text(), nullable=False),
    sa.Column('version_no', sa.Integer(), nullable=False),
    sa.Column('content_hash', sa.Text(), nullable=False),
    sa.Column('manifest_json', sa.Text(), nullable=False),
    sa.Column('source_type', sa.Text(), nullable=False),
    sa.Column('source_ref', sa.Text(), nullable=True),
    sa.Column('parent_refs_json', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('validation_status', sa.Text(), nullable=False),
    sa.Column('rights_status', sa.Text(), nullable=False),
    sa.Column('created_by', sa.Text(), nullable=False),
    sa.Column('immutable_at', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("status IN ('DRAFT','QUARANTINED','VALIDATED','APPROVED','LOCKED','SUPERSEDED','REJECTED')", name='ck_studio_version_status'),
    sa.ForeignKeyConstraint(['asset_id'], ['studio_assets.id'], ),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('asset_id', 'version_no', name='uq_studio_version_no')
    )
    op.create_index('ix_studio_versions_hash', 'studio_asset_versions', ['workspace_id', 'content_hash'], unique=False)
    op.create_table('studio_asset_work_orders',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('campaign_id', sa.Text(), nullable=False),
    sa.Column('asset_id', sa.Text(), nullable=True),
    sa.Column('asset_type', sa.Text(), nullable=False),
    sa.Column('operation', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('requirements_json', sa.Text(), nullable=False),
    sa.Column('reuse_policy', sa.Text(), nullable=False),
    sa.Column('review_policy', sa.Text(), nullable=False),
    sa.Column('reuse_result', sa.Text(), nullable=True),
    sa.Column('reuse_detail_json', sa.Text(), nullable=True),
    sa.Column('chosen_version_id', sa.Text(), nullable=True),
    sa.Column('requested_by', sa.Text(), nullable=False),
    sa.Column('idempotency_key', sa.Text(), nullable=True),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("operation IN ('CREATE','EXTRA_ANGLE','REVISE','PATCH_PANELS')", name='ck_studio_wo_operation'),
    sa.CheckConstraint("status IN ('PLANNED','REUSE_CHECKED','PROMPT_REVIEW','READY','GENERATING','COMPLETED','FAILED','CANCELLED')", name='ck_studio_wo_status'),
    sa.ForeignKeyConstraint(['asset_id'], ['studio_assets.id'], ),
    sa.ForeignKeyConstraint(['campaign_id'], ['studio_campaigns.id'], ),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'idempotency_key', name='uq_studio_wo_idem')
    )
    op.create_table('studio_asset_locks',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('asset_version_id', sa.Text(), nullable=False),
    sa.Column('content_hash', sa.Text(), nullable=False),
    sa.Column('approval_decision_id', sa.Text(), nullable=False),
    sa.Column('lock_scope', sa.Text(), nullable=False),
    sa.Column('locked_by', sa.Text(), nullable=False),
    sa.Column('released_at', sa.Text(), nullable=True),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['approval_decision_id'], ['studio_approval_decisions.id'], ),
    sa.ForeignKeyConstraint(['asset_version_id'], ['studio_asset_versions.id'], ),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_studio_lock_version', 'studio_asset_locks', ['asset_version_id'], unique=False)
    op.create_table('studio_asset_panels',
    sa.Column('asset_version_id', sa.Text(), nullable=False),
    sa.Column('panel_code', sa.Text(), nullable=False),
    sa.Column('variant_no', sa.Integer(), nullable=False),
    sa.Column('storage_key', sa.Text(), nullable=False),
    sa.Column('content_hash', sa.Text(), nullable=False),
    sa.Column('mime_type', sa.Text(), nullable=False),
    sa.Column('width', sa.Integer(), nullable=False),
    sa.Column('height', sa.Integer(), nullable=False),
    sa.Column('alpha_channel', sa.Integer(), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('source_panel_id', sa.Text(), nullable=True),
    sa.Column('generation_record_id', sa.Text(), nullable=True),
    sa.Column('metadata_json', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['asset_version_id'], ['studio_asset_versions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('asset_version_id', 'panel_code', 'variant_no', name='uq_studio_panel')
    )
    op.create_table('studio_asset_rights',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('asset_version_id', sa.Text(), nullable=False),
    sa.Column('source', sa.Text(), nullable=False),
    sa.Column('owner', sa.Text(), nullable=False),
    sa.Column('license_type', sa.Text(), nullable=False),
    sa.Column('allowed_use_json', sa.Text(), nullable=False),
    sa.Column('territory_json', sa.Text(), nullable=False),
    sa.Column('expires_at', sa.Text(), nullable=True),
    sa.Column('evidence_uri', sa.Text(), nullable=True),
    sa.Column('reviewed_by', sa.Text(), nullable=True),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("status IN ('UNKNOWN','PENDING','CLEARED','RESTRICTED','EXPIRED')", name='ck_studio_rights_status'),
    sa.ForeignKeyConstraint(['asset_version_id'], ['studio_asset_versions.id'], ),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('asset_version_id', name='uq_studio_rights_version')
    )
    op.create_table('studio_asset_usages',
    sa.Column('workspace_id', sa.Text(), nullable=False),
    sa.Column('asset_version_id', sa.Text(), nullable=False),
    sa.Column('panel_id', sa.Text(), nullable=True),
    sa.Column('consumer_type', sa.Text(), nullable=False),
    sa.Column('consumer_id', sa.Text(), nullable=False),
    sa.Column('reference_role', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['asset_version_id'], ['studio_asset_versions.id'], ),
    sa.ForeignKeyConstraint(['workspace_id'], ['studio_workspaces.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('asset_version_id', 'consumer_type', 'consumer_id', 'reference_role', name='uq_studio_usage')
    )
    op.create_table('studio_asset_work_order_panels',
    sa.Column('work_order_id', sa.Text(), nullable=False),
    sa.Column('panel_code', sa.Text(), nullable=False),
    sa.Column('required', sa.Integer(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('selected_panel_id', sa.Text(), nullable=True),
    sa.Column('failure_reason', sa.Text(), nullable=True),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['work_order_id'], ['studio_asset_work_orders.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('work_order_id', 'panel_code', name='uq_studio_wo_panel')
    )
    op.create_table('studio_view_sets',
    sa.Column('asset_version_id', sa.Text(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('required_panel_codes_json', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['asset_version_id'], ['studio_asset_versions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('asset_version_id', 'kind', name='uq_studio_viewset')
    )
    op.create_table('studio_material_states',
    sa.Column('asset_version_id', sa.Text(), nullable=False),
    sa.Column('state_kind', sa.Text(), nullable=False),
    sa.Column('panel_id', sa.Text(), nullable=True),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.Text(), nullable=False),
    sa.CheckConstraint("state_kind IN ('EXTRUDED','SPREAD','THIN_LAYER')", name='ck_studio_material_kind'),
    sa.ForeignKeyConstraint(['asset_version_id'], ['studio_asset_versions.id'], ),
    sa.ForeignKeyConstraint(['panel_id'], ['studio_asset_panels.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('asset_version_id', 'state_kind', name='uq_studio_material_state')
    )

    # Immutability: core content of versioned artifacts can never be overwritten.
    for table, columns in IMMUTABLE.items():
        guard = " OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in columns)
        op.execute(
            f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE ON {table} "
            f"WHEN {guard} BEGIN SELECT RAISE(ABORT, 'STUDIO_IMMUTABLE'); END"
        )
        op.execute(
            f"CREATE TRIGGER trg_{table}_nodelete BEFORE DELETE ON {table} "
            "BEGIN SELECT RAISE(ABORT, 'STUDIO_IMMUTABLE'); END"
        )
    for table in APPEND_ONLY:
        op.execute(
            f"CREATE TRIGGER trg_{table}_noupdate BEFORE UPDATE ON {table} "
            "BEGIN SELECT RAISE(ABORT, 'STUDIO_APPEND_ONLY'); END"
        )
        op.execute(
            f"CREATE TRIGGER trg_{table}_nodelete BEFORE DELETE ON {table} "
            "BEGIN SELECT RAISE(ABORT, 'STUDIO_APPEND_ONLY'); END"
        )


def downgrade() -> None:
    op.drop_table('studio_material_states')
    op.drop_table('studio_view_sets')
    op.drop_table('studio_asset_work_order_panels')
    op.drop_table('studio_asset_usages')
    op.drop_table('studio_asset_rights')
    op.drop_table('studio_asset_panels')
    op.drop_table('studio_asset_locks')
    op.drop_table('studio_asset_work_orders')
    op.drop_table('studio_asset_versions')
    op.drop_table('studio_prompt_reviews')
    op.drop_table('studio_assets')
    op.drop_table('studio_approval_decisions')
    op.drop_table('studio_workspace_members')
    op.drop_table('studio_uploads')
    op.drop_table('studio_prompt_artifacts')
    op.drop_table('studio_campaigns')
    op.drop_table('studio_brand_profile_versions')
    op.drop_table('studio_bible_versions')
    op.drop_table('studio_asset_impact_analyses')
    op.drop_table('studio_approval_requests')
    op.drop_table('studio_api_tokens')
    op.drop_table('studio_workspaces')
    op.drop_table('studio_users')
    op.drop_table('studio_outbox_events')
    op.drop_table('studio_idempotency_keys')
    op.drop_table('studio_audit_log')
