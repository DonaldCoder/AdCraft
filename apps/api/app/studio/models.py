"""SQLAlchemy tables for the Studio domain (workspace-scoped, version-immutable)."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Float, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.persistence.models import Base
from app.studio import domain as d


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ",".join(f"'{v}'" for v in values) + ")"


class _Stamped:
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)


class StudioWorkspace(_Stamped, Base):
    __tablename__ = "studio_workspaces"
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="ACTIVE")


class StudioUser(_Stamped, Base):
    __tablename__ = "studio_users"
    email: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False, default="HUMAN")
    __table_args__ = (CheckConstraint(_in("kind", ("HUMAN", "SERVICE")), name="ck_studio_users_kind"),)


class StudioMember(_Stamped, Base):
    __tablename__ = "studio_workspace_members"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("studio_users.id"), nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="ACTIVE")
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_studio_member"),
        CheckConstraint(_in("role", d.ROLES), name="ck_studio_member_role"),
    )


class StudioApiToken(_Stamped, Base):
    __tablename__ = "studio_api_tokens"
    user_id: Mapped[str] = mapped_column(ForeignKey("studio_users.id"), nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    revoked_at: Mapped[str | None] = mapped_column(Text)


class StudioCampaign(_Stamped, Base):
    __tablename__ = "studio_campaigns"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="DRAFT")
    brief_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    brief_hash: Mapped[str] = mapped_column(Text, nullable=False)
    canvas_workflow_id: Mapped[str | None] = mapped_column(Text)
    brand_profile_version_id: Mapped[str | None] = mapped_column(Text)
    budget_limit_fen: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="CNY")
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (
        CheckConstraint("budget_limit_fen >= 0", name="ck_studio_campaign_budget"),
        Index("ix_studio_campaigns_ws", "workspace_id", "created_at"),
    )


class StudioAsset(_Stamped, Base):
    __tablename__ = "studio_assets"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str | None] = mapped_column(ForeignKey("studio_campaigns.id"))
    asset_code: Mapped[str] = mapped_column(Text, nullable=False)
    asset_type: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    logical_key: Mapped[str] = mapped_column(Text, nullable=False)
    parent_asset_id: Mapped[str | None] = mapped_column(ForeignKey("studio_assets.id"))
    current_version_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="ACTIVE")
    semantic_role: Mapped[str | None] = mapped_column(Text)
    brand: Mapped[str | None] = mapped_column(Text)
    sku: Mapped[str | None] = mapped_column(Text)
    scene_occupancy: Mapped[str] = mapped_column(Text, nullable=False, default="UNSPECIFIED")
    attributes_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (
        UniqueConstraint("workspace_id", "asset_code", name="uq_studio_asset_code"),
        CheckConstraint(_in("asset_type", d.ASSET_TYPES), name="ck_studio_asset_type"),
        CheckConstraint(_in("scene_occupancy", d.SCENE_OCCUPANCIES), name="ck_studio_asset_scene_occupancy"),
        Index("ix_studio_assets_ws_type", "workspace_id", "asset_type"),
    )


class StudioAssetVersion(_Stamped, Base):
    __tablename__ = "studio_asset_versions"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    asset_id: Mapped[str] = mapped_column(ForeignKey("studio_assets.id"), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    manifest_json: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    source_ref: Mapped[str | None] = mapped_column(Text)
    parent_refs_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    validation_status: Mapped[str] = mapped_column(Text, nullable=False, default="PENDING")
    validation_report_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    rights_status: Mapped[str] = mapped_column(Text, nullable=False, default="UNKNOWN")
    quality_score: Mapped[float | None] = mapped_column(Float)
    source_trust: Mapped[float] = mapped_column(Float, nullable=False, default=0.8)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    immutable_at: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (
        UniqueConstraint("asset_id", "version_no", name="uq_studio_version_no"),
        CheckConstraint(_in("status", d.VERSION_STATUSES), name="ck_studio_version_status"),
        Index("ix_studio_versions_hash", "workspace_id", "content_hash"),
    )


class StudioViewSet(_Stamped, Base):
    __tablename__ = "studio_view_sets"
    asset_version_id: Mapped[str] = mapped_column(ForeignKey("studio_asset_versions.id"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    required_panel_codes_json: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("asset_version_id", "kind", name="uq_studio_viewset"),)


class StudioPanel(_Stamped, Base):
    __tablename__ = "studio_asset_panels"
    asset_version_id: Mapped[str] = mapped_column(ForeignKey("studio_asset_versions.id"), nullable=False)
    panel_code: Mapped[str] = mapped_column(Text, nullable=False)
    variant_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(Text, nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    alpha_channel: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    source_panel_id: Mapped[str | None] = mapped_column(Text)
    generation_record_id: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    __table_args__ = (
        UniqueConstraint("asset_version_id", "panel_code", "variant_no", name="uq_studio_panel"),
    )


class StudioMaterialState(_Stamped, Base):
    """Three independent product material states, each with its own exact panel."""

    __tablename__ = "studio_material_states"
    asset_version_id: Mapped[str] = mapped_column(ForeignKey("studio_asset_versions.id"), nullable=False)
    state_kind: Mapped[str] = mapped_column(Text, nullable=False)
    panel_id: Mapped[str | None] = mapped_column(ForeignKey("studio_asset_panels.id"))
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    __table_args__ = (
        UniqueConstraint("asset_version_id", "state_kind", name="uq_studio_material_state"),
        CheckConstraint(_in("state_kind", d.MATERIAL_STATES), name="ck_studio_material_kind"),
    )


class StudioRights(_Stamped, Base):
    __tablename__ = "studio_asset_rights"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    asset_version_id: Mapped[str] = mapped_column(ForeignKey("studio_asset_versions.id"), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    owner: Mapped[str] = mapped_column(Text, nullable=False, default="UNKNOWN")
    license_type: Mapped[str] = mapped_column(Text, nullable=False, default="UNKNOWN")
    allowed_use_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    territory_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    expires_at: Mapped[str | None] = mapped_column(Text)
    evidence_uri: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="UNKNOWN")
    __table_args__ = (
        UniqueConstraint("asset_version_id", name="uq_studio_rights_version"),
        CheckConstraint(_in("status", d.RIGHTS_STATUSES), name="ck_studio_rights_status"),
    )


class StudioUpload(_Stamped, Base):
    __tablename__ = "studio_uploads"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str | None] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    declared_mime: Mapped[str] = mapped_column(Text, nullable=False)
    declared_size: Mapped[int] = mapped_column(Integer, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="INITIATED")
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str | None] = mapped_column(Text)
    detail_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    error_code: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (
        CheckConstraint(
            _in("status", ("INITIATED", "UPLOADED", "INGESTED", "QUARANTINED", "EXPIRED")),
            name="ck_studio_upload_status",
        ),
    )


class StudioArtworkManifest(_Stamped, Base):
    """5.5 Artwork Manifest: preserves key texts, logos, barcodes, and regions for deterministic L0 compositing."""

    __tablename__ = "studio_artwork_manifests"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    asset_version_id: Mapped[str] = mapped_column(ForeignKey("studio_asset_versions.id"), nullable=False)
    label_source: Mapped[str] = mapped_column(Text, nullable=False, default="L0")
    key_texts_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    logos_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    barcodes_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    regions_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    source_fact_grade: Mapped[str] = mapped_column(Text, nullable=False, default="L0_OFFICIAL")
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (
        UniqueConstraint("asset_version_id", name="uq_studio_artwork_manifest_version"),
        CheckConstraint(_in("source_fact_grade", d.SOURCE_FACT_GRADES), name="ck_studio_artwork_fact_grade"),
    )


class StudioWorkOrder(_Stamped, Base):
    __tablename__ = "studio_asset_work_orders"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    asset_id: Mapped[str | None] = mapped_column(ForeignKey("studio_assets.id"))
    asset_type: Mapped[str] = mapped_column(Text, nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    requirements_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    input_refs_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    reuse_policy: Mapped[str] = mapped_column(Text, nullable=False, default="RULES")
    review_policy: Mapped[str] = mapped_column(Text, nullable=False, default="REVIEW_REQUIRED")
    generation_profile_id: Mapped[str | None] = mapped_column(Text)
    acceptance_policy_id: Mapped[str | None] = mapped_column(Text)
    budget_reservation_json: Mapped[str | None] = mapped_column(Text)
    depends_on_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    specialist_agent: Mapped[str | None] = mapped_column(Text)
    reuse_result: Mapped[str | None] = mapped_column(Text)
    reuse_detail_json: Mapped[str | None] = mapped_column(Text)
    chosen_version_id: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint(_in("status", d.WORK_ORDER_STATUSES), name="ck_studio_wo_status"),
        CheckConstraint(_in("operation", d.WORK_ORDER_OPERATIONS), name="ck_studio_wo_operation"),
        CheckConstraint(_in("review_policy", d.PROMPT_REVIEW_POLICIES), name="ck_studio_wo_review_policy"),
        UniqueConstraint("workspace_id", "idempotency_key", name="uq_studio_wo_idem"),
    )


class StudioWorkOrderPanel(_Stamped, Base):
    __tablename__ = "studio_asset_work_order_panels"
    work_order_id: Mapped[str] = mapped_column(ForeignKey("studio_asset_work_orders.id"), nullable=False)
    panel_code: Mapped[str] = mapped_column(Text, nullable=False)
    required: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="MISSING")
    selected_panel_id: Mapped[str | None] = mapped_column(Text)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("work_order_id", "panel_code", name="uq_studio_wo_panel"),)


class StudioPromptArtifact(_Stamped, Base):
    __tablename__ = "studio_prompt_artifacts"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    work_order_id: Mapped[str | None] = mapped_column(Text)
    template_id: Mapped[str] = mapped_column(Text, nullable=False)
    template_version: Mapped[int] = mapped_column(Integer, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    body_storage_key: Mapped[str | None] = mapped_column(Text)
    prompt_hash: Mapped[str] = mapped_column(Text, nullable=False)
    context_hash: Mapped[str | None] = mapped_column(Text)
    variables_json: Mapped[str] = mapped_column(Text, nullable=False)
    reference_versions_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    compiler_version: Mapped[str] = mapped_column(Text, nullable=False)
    review_policy: Mapped[str] = mapped_column(Text, nullable=False, default="REVIEW_REQUIRED")
    policy_decision_json: Mapped[str | None] = mapped_column(Text)
    parent_prompt_id: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("workspace_id", "prompt_hash", name="uq_studio_prompt_hash"),)


class StudioPromptReview(_Stamped, Base):
    __tablename__ = "studio_prompt_reviews"
    prompt_artifact_id: Mapped[str] = mapped_column(ForeignKey("studio_prompt_artifacts.id"), nullable=False)
    prompt_hash: Mapped[str] = mapped_column(Text, nullable=False)
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    reviewer_id: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    __table_args__ = (
        UniqueConstraint("prompt_artifact_id", "reviewer_id", name="uq_studio_prompt_review"),
        CheckConstraint(_in("decision", d.REVIEW_DECISIONS), name="ck_studio_prompt_decision"),
    )


class StudioApprovalRequest(_Stamped, Base):
    __tablename__ = "studio_approval_requests"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str | None] = mapped_column(Text)
    gate_code: Mapped[str] = mapped_column(Text, nullable=False)
    artifact_type: Mapped[str] = mapped_column(Text, nullable=False)
    artifact_id: Mapped[str] = mapped_column(Text, nullable=False)
    artifact_version_id: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="PENDING")
    produced_by: Mapped[str] = mapped_column(Text, nullable=False)
    requested_by: Mapped[str] = mapped_column(Text, nullable=False)
    lock_on_approval: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    __table_args__ = (
        CheckConstraint(_in("gate_code", d.GATES), name="ck_studio_approval_gate"),
        CheckConstraint(
            _in("status", ("PENDING", "APPROVED", "REJECTED", "CHANGES_REQUESTED", "SUPERSEDED", "REVOKED")),
            name="ck_studio_approval_status",
        ),
        Index("ix_studio_approval_pending", "workspace_id", "status"),
    )


class StudioApprovalDecision(_Stamped, Base):
    __tablename__ = "studio_approval_decisions"
    approval_request_id: Mapped[str] = mapped_column(ForeignKey("studio_approval_requests.id"), nullable=False)
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    reviewer_id: Mapped[str] = mapped_column(Text, nullable=False)
    artifact_version_id: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    __table_args__ = (
        UniqueConstraint("approval_request_id", name="uq_studio_one_decision"),
        CheckConstraint(_in("decision", d.REVIEW_DECISIONS), name="ck_studio_decision_value"),
    )


class StudioAssetLock(_Stamped, Base):
    __tablename__ = "studio_asset_locks"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    asset_version_id: Mapped[str] = mapped_column(ForeignKey("studio_asset_versions.id"), nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    approval_decision_id: Mapped[str] = mapped_column(ForeignKey("studio_approval_decisions.id"), nullable=False)
    lock_scope: Mapped[str] = mapped_column(Text, nullable=False, default="CAMPAIGN")
    locked_by: Mapped[str] = mapped_column(Text, nullable=False)
    released_at: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (Index("ix_studio_lock_version", "asset_version_id"),)


class StudioAssetUsage(_Stamped, Base):
    __tablename__ = "studio_asset_usages"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    asset_version_id: Mapped[str] = mapped_column(ForeignKey("studio_asset_versions.id"), nullable=False)
    panel_id: Mapped[str | None] = mapped_column(Text)
    consumer_type: Mapped[str] = mapped_column(Text, nullable=False)
    consumer_id: Mapped[str] = mapped_column(Text, nullable=False)
    reference_role: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="CURRENT")
    __table_args__ = (
        UniqueConstraint("asset_version_id", "consumer_type", "consumer_id", "reference_role", name="uq_studio_usage"),
    )


class StudioImpactAnalysis(_Stamped, Base):
    __tablename__ = "studio_asset_impact_analyses"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    asset_id: Mapped[str] = mapped_column(Text, nullable=False)
    old_version_id: Mapped[str] = mapped_column(Text, nullable=False)
    new_version_id: Mapped[str] = mapped_column(Text, nullable=False)
    affected_json: Mapped[str] = mapped_column(Text, nullable=False)


class StudioBible(_Stamped, Base):
    """Versioned Production Bible (six kinds); each version is hash-addressed and immutable."""

    __tablename__ = "studio_bible_versions"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str | None] = mapped_column(Text)
    bible_type: Mapped[str] = mapped_column(Text, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_json: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="DRAFT")
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (
        UniqueConstraint("workspace_id", "campaign_id", "bible_type", "key", "version_no", name="uq_studio_bible"),
        CheckConstraint(_in("bible_type", d.BIBLE_TYPES), name="ck_studio_bible_type"),
    )


class StudioBrandProfile(_Stamped, Base):
    __tablename__ = "studio_brand_profile_versions"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_json: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("workspace_id", "version_no", name="uq_studio_brand_version"),)


class StudioAuditLog(Base):
    __tablename__ = "studio_audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    subject_type: Mapped[str] = mapped_column(Text, nullable=False)
    subject_id: Mapped[str] = mapped_column(Text, nullable=False)
    detail_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    occurred_at: Mapped[str] = mapped_column(Text, nullable=False)


class StudioOutbox(Base):
    __tablename__ = "studio_outbox_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str | None] = mapped_column(Text)
    aggregate_type: Mapped[str] = mapped_column(Text, nullable=False)
    aggregate_id: Mapped[str] = mapped_column(Text, nullable=False)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[str] = mapped_column(Text, nullable=False)
    published_at: Mapped[str | None] = mapped_column(Text)
    publish_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    __table_args__ = (Index("ix_studio_outbox_unpublished", "published_at", "id"),)


class StudioIdempotency(Base):
    __tablename__ = "studio_idempotency_keys"
    workspace_id: Mapped[str] = mapped_column(Text, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


# ---------------------------------------------------------------- m2: agents
AGENT_TASK_STATUSES = (
    "CREATED", "READY", "DISPATCHED", "RUNNING", "SUCCEEDED", "WAITING_INPUT", "RETRY_WAIT", "FAILED",
    "CONTRACT_FAILED", "CANCEL_REQUESTED", "CANCELLED", "DEAD_LETTER",
)
AGENT_RUN_STATUSES = ("QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELLED")


class StudioAgentDefinition(_Stamped, Base):
    """Global, immutable-per-version Agent Registry entry (A0-A9)."""

    __tablename__ = "studio_agent_definitions"
    agent_id: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="ACTIVE")
    activation: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_text: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_hash: Mapped[str] = mapped_column(Text, nullable=False)
    input_schema_json: Mapped[str] = mapped_column(Text, nullable=False)
    output_schema_json: Mapped[str] = mapped_column(Text, nullable=False)
    produces_json: Mapped[str] = mapped_column(Text, nullable=False)
    tools_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    permissions_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    limits_json: Mapped[str] = mapped_column(Text, nullable=False)
    model_config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    eval_set_version: Mapped[str] = mapped_column(Text, nullable=False, default="none")
    definition_hash: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (
        UniqueConstraint("agent_id", "version", name="uq_studio_agent_def"),
        CheckConstraint(_in("status", ("DRAFT", "TESTING", "ACTIVE", "DEPRECATED", "DISABLED")), name="ck_studio_agent_def_status"),
        CheckConstraint(_in("activation", ("ALWAYS_AVAILABLE", "WORKFLOW_TRIGGERED", "ON_DEMAND", "QUALITY_GATE", "HUMAN_ONLY")), name="ck_studio_agent_def_activation"),
    )


class StudioAgentBinding(_Stamped, Base):
    """A Campaign pins one definition version per agent; it never moves mid-run."""

    __tablename__ = "studio_agent_bindings"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    agent_id: Mapped[str] = mapped_column(Text, nullable=False)
    agent_version: Mapped[str] = mapped_column(Text, nullable=False)
    definition_hash: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    __table_args__ = (UniqueConstraint("campaign_id", "agent_id", name="uq_studio_agent_binding"),)


class StudioArtifact(_Stamped, Base):
    """Immutable structured output of an agent or a human; downstream work pins (id, content_hash)."""

    __tablename__ = "studio_artifacts"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    artifact_type: Mapped[str] = mapped_column(Text, nullable=False)
    schema_version: Mapped[str] = mapped_column(Text, nullable=False)
    content_json: Mapped[str] = mapped_column(Text, nullable=False)
    input_refs_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    task_id: Mapped[str | None] = mapped_column(Text)
    run_id: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (Index("ix_studio_artifacts_campaign", "campaign_id", "artifact_type"),)


class StudioAgentTask(_Stamped, Base):
    __tablename__ = "studio_agent_tasks"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    agent_id: Mapped[str] = mapped_column(Text, nullable=False)
    agent_version: Mapped[str] = mapped_column(Text, nullable=False)
    task_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="CREATED")
    params_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    input_refs_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    output_refs_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    parent_task_id: Mapped[str | None] = mapped_column(Text)
    workflow_id: Mapped[str | None] = mapped_column(Text)
    stage: Mapped[str | None] = mapped_column(Text)
    last_error_code: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (
        UniqueConstraint("workspace_id", "idempotency_key", name="uq_studio_agent_task_idem"),
        CheckConstraint(_in("status", AGENT_TASK_STATUSES), name="ck_studio_agent_task_status"),
        Index("ix_studio_agent_tasks_campaign", "campaign_id", "status"),
    )


class StudioTaskDependency(_Stamped, Base):
    __tablename__ = "studio_agent_task_deps"
    task_id: Mapped[str] = mapped_column(ForeignKey("studio_agent_tasks.id"), nullable=False)
    depends_on_task_id: Mapped[str] = mapped_column(ForeignKey("studio_agent_tasks.id"), nullable=False)
    requires_gate: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("task_id", "depends_on_task_id", "requires_gate", name="uq_studio_task_dep"),)


class StudioAgentRun(_Stamped, Base):
    __tablename__ = "studio_agent_runs"
    task_id: Mapped[str] = mapped_column(ForeignKey("studio_agent_tasks.id"), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="QUEUED")
    model_profile_id: Mapped[str | None] = mapped_column(Text)
    context_pack_hash: Mapped[str | None] = mapped_column(Text)
    usage_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    cost_fen: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    trace_id: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("task_id", "attempt_no", name="uq_studio_agent_run_attempt"),
        CheckConstraint(_in("status", AGENT_RUN_STATUSES), name="ck_studio_agent_run_status"),
    )


class StudioLlmProfile(_Stamped, Base):
    """OpenAI-compatible model profile. Only a secret *reference* (env var name) is stored, never the key."""

    __tablename__ = "studio_llm_profiles"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    preset: Mapped[str] = mapped_column(Text, nullable=False)
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    secret_ref: Mapped[str | None] = mapped_column(Text)
    params_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    data_policy: Mapped[str] = mapped_column(Text, nullable=False, default="THIRD_PARTY_RELAY_ACKNOWLEDGED")
    price_in_fen_per_mtok: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    price_out_fen_per_mtok: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    capabilities_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    is_workspace_default: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fallback_profile_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="ACTIVE")
    __table_args__ = (UniqueConstraint("workspace_id", "name", name="uq_studio_llm_profile_name"),)


class StudioLlmCall(_Stamped, Base):
    """Append-only usage ledger; request_key makes a retried call replay instead of re-billing."""

    __tablename__ = "studio_llm_calls"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    request_key: Mapped[str] = mapped_column(Text, nullable=False)
    run_id: Mapped[str | None] = mapped_column(Text)
    profile_id: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_fen: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    response_text: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    trace_id: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("workspace_id", "request_key", name="uq_studio_llm_request_key"),)


class StudioWorkflowRun(_Stamped, Base):
    __tablename__ = "studio_workflow_runs"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    workflow_id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    workflow_type: Mapped[str] = mapped_column(Text, nullable=False)
    definition_version: Mapped[str] = mapped_column(Text, nullable=False)
    stage: Mapped[str] = mapped_column(Text, nullable=False, default="STARTED")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="RUNNING")
    state_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class StudioScene(_Stamped, Base):
    """Scene with the Beat / Conflict / Stakes / Turn structure, derived from the selected treatment's script."""
    __tablename__ = "studio_scenes"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    scene_code: Mapped[str] = mapped_column(Text, nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    beat: Mapped[str] = mapped_column(Text, nullable=False)
    conflict: Mapped[str] = mapped_column(Text, nullable=False)
    stakes: Mapped[str] = mapped_column(Text, nullable=False)
    turn: Mapped[str] = mapped_column(Text, nullable=False)
    source_artifact_id: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("campaign_id", "scene_code", name="uq_studio_scene_code"),)


class StudioShot(_Stamped, Base):
    __tablename__ = "studio_shots"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    scene_id: Mapped[str | None] = mapped_column(ForeignKey("studio_scenes.id"))
    shot_code: Mapped[str] = mapped_column(Text, nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    aspect: Mapped[str] = mapped_column(Text, nullable=False, default="9:16")
    __table_args__ = (UniqueConstraint("campaign_id", "shot_code", name="uq_studio_shot_code"),)


class StudioShotPackage(_Stamped, Base):
    """Immutable, versioned shot package. References inside are exact (asset_version_id, panel_code), never 'latest'."""
    __tablename__ = "studio_shot_packages"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    shot_id: Mapped[str] = mapped_column(ForeignKey("studio_shots.id"), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_json: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    source_artifact_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("shot_id", "version_no", name="uq_studio_shot_package_version"),)


class StudioReferenceBundle(_Stamped, Base):
    """Resolved reference set for one shot package version; later asset versions never alter it."""
    __tablename__ = "studio_reference_bundles"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    shot_package_id: Mapped[str] = mapped_column(ForeignKey("studio_shot_packages.id"), nullable=False)
    refs_json: Mapped[str] = mapped_column(Text, nullable=False)
    bundle_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("shot_package_id", name="uq_studio_bundle_package"),)


class StudioCompiledPrompt(_Stamped, Base):
    """Result of the deterministic compiler. BLOCKED rows carry the failing check codes and no prompt."""
    __tablename__ = "studio_compiled_prompts"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    shot_package_id: Mapped[str] = mapped_column(ForeignKey("studio_shot_packages.id"), nullable=False)
    bundle_hash: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_artifact_id: Mapped[str | None] = mapped_column(Text)
    checks_json: Mapped[str] = mapped_column(Text, nullable=False)
    compiler_version: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (CheckConstraint(_in("status", ("COMPILED", "BLOCKED")), name="ck_studio_compiled_status"),
                      Index("ix_studio_compiled_pkg", "shot_package_id", "created_at"))


# --------------------------------------------------------------------------- m4: generation, budget, ledger
JOB_STATUSES = ("CREATED", "VALIDATED", "BUDGET_RESERVED", "SUBMITTING", "SUBMITTED", "RUNNING", "COLLECTING", "SUCCEEDED",
                "SUBMIT_UNKNOWN", "RECONCILING", "MANUAL_RECONCILIATION", "FAILED", "CANCEL_REQUESTED", "CANCELLED", "RESULT_INVALID")


class StudioCapability(_Stamped, Base):
    """Capability Registry: what a provider/model can do, its limits and its price (fen)."""
    __tablename__ = "studio_capabilities"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    provider_id: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[str] = mapped_column(Text, nullable=False)
    model_version: Mapped[str] = mapped_column(Text, nullable=False, default="")
    enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    limits_json: Mapped[str] = mapped_column(Text, nullable=False)
    price_unit: Mapped[str] = mapped_column(Text, nullable=False)
    price_fen: Mapped[int | None] = mapped_column(Integer)
    supports_webhook: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    supports_request_key_lookup: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    __table_args__ = (UniqueConstraint("workspace_id", "code", name="uq_studio_cap_code"),
                      CheckConstraint(_in("kind", ("IMAGE", "VIDEO")), name="ck_studio_cap_kind"),
                      CheckConstraint(_in("price_unit", ("PER_SECOND", "PER_IMAGE")), name="ck_studio_cap_unit"))


class StudioGenerationJob(_Stamped, Base):
    __tablename__ = "studio_generation_jobs"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    shot_id: Mapped[str | None] = mapped_column(ForeignKey("studio_shots.id"))
    work_order_id: Mapped[str | None] = mapped_column(Text)
    panel_code: Mapped[str | None] = mapped_column(Text)
    capability_code: Mapped[str] = mapped_column(Text, nullable=False)
    operation_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_artifact_id: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_hash: Mapped[str] = mapped_column(Text, nullable=False)
    approval_request_id: Mapped[str | None] = mapped_column(Text)
    params_json: Mapped[str] = mapped_column(Text, nullable=False)
    params_hash: Mapped[str] = mapped_column(Text, nullable=False)
    references_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    client_request_key: Mapped[str] = mapped_column(Text, nullable=False)
    estimated_fen: Mapped[int] = mapped_column(Integer, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    collect_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reconcile_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(Text)
    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_until: Mapped[str | None] = mapped_column(Text)
    next_action_at: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (CheckConstraint(_in("status", JOB_STATUSES), name="ck_studio_job_status"),
                      UniqueConstraint("workspace_id", "idempotency_key", name="uq_studio_job_idem"),
                      Index("ix_studio_job_status", "status", "next_action_at"))


class StudioSubmissionIntent(_Stamped, Base):
    """Written and committed BEFORE any provider call so a crash can never lead to a blind second submit."""
    __tablename__ = "studio_submission_intents"
    job_id: Mapped[str] = mapped_column(ForeignKey("studio_generation_jobs.id"), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    client_request_key: Mapped[str] = mapped_column(Text, nullable=False)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="INTENDED")
    __table_args__ = (UniqueConstraint("job_id", "attempt_no", name="uq_studio_intent_attempt"),
                      CheckConstraint(_in("status", ("INTENDED", "ACCEPTED", "REJECTED", "UNKNOWN", "NOT_ACCEPTED")), name="ck_studio_intent_status"))


class StudioProviderAttempt(_Stamped, Base):
    """One confirmed provider outcome for an intent. Immutable; later state lives in the ProviderTask."""
    __tablename__ = "studio_provider_attempts"
    job_id: Mapped[str] = mapped_column(ForeignKey("studio_generation_jobs.id"), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_id: Mapped[str] = mapped_column(Text, nullable=False)
    provider_request_id: Mapped[str | None] = mapped_column(Text)
    provider_job_id: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)
    response_summary_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    error_code: Mapped[str | None] = mapped_column(Text)
    via: Mapped[str] = mapped_column(Text, nullable=False, default="SUBMIT")
    submitted_at: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("job_id", "attempt_no", name="uq_studio_attempt_no"),
                      UniqueConstraint("provider_id", "provider_job_id", name="uq_studio_attempt_provider_job"),
                      CheckConstraint(_in("outcome", ("ACCEPTED", "REJECTED")), name="ck_studio_attempt_outcome"))


class StudioProviderTask(_Stamped, Base):
    """The external task as last observed (monotonic status)."""
    __tablename__ = "studio_provider_tasks"
    job_id: Mapped[str] = mapped_column(ForeignKey("studio_generation_jobs.id"), nullable=False, unique=True)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("studio_provider_attempts.id"), nullable=False)
    provider_id: Mapped[str] = mapped_column(Text, nullable=False)
    provider_job_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="QUEUED")
    status_rank: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    raw_status: Mapped[str | None] = mapped_column(Text)
    output_url: Mapped[str | None] = mapped_column(Text)
    cost_fen: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(Text)
    last_polled_at: Mapped[str | None] = mapped_column(Text)
    poll_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    __table_args__ = (UniqueConstraint("provider_id", "provider_job_id", name="uq_studio_task_provider_job"),
                      CheckConstraint(_in("status", ("QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED")), name="ck_studio_task_status"))


class StudioProviderEvent(_Stamped, Base):
    __tablename__ = "studio_provider_events"
    provider_id: Mapped[str] = mapped_column(Text, nullable=False)
    event_id: Mapped[str] = mapped_column(Text, nullable=False)
    provider_job_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    payload_hash: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    __table_args__ = (UniqueConstraint("provider_id", "event_id", name="uq_studio_event_id"),)


class StudioGenerationRecord(_Stamped, Base):
    """Provenance of one finished job (immutable)."""
    __tablename__ = "studio_generation_records"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    job_id: Mapped[str] = mapped_column(ForeignKey("studio_generation_jobs.id"), nullable=False, unique=True)
    operation_type: Mapped[str] = mapped_column(Text, nullable=False)
    provider_id: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[str] = mapped_column(Text, nullable=False)
    model_version: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_hash: Mapped[str] = mapped_column(Text, nullable=False)
    params_json: Mapped[str] = mapped_column(Text, nullable=False)
    references_json: Mapped[str] = mapped_column(Text, nullable=False)
    estimated_fen: Mapped[int] = mapped_column(Integer, nullable=False)
    actual_fen: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_basis: Mapped[str] = mapped_column(Text, nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    output_storage_key: Mapped[str | None] = mapped_column(Text)
    output_hash: Mapped[str | None] = mapped_column(Text)
    output_info_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    error_code: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (CheckConstraint(_in("status", ("SUCCEEDED", "FAILED", "RESULT_INVALID")), name="ck_studio_genrec_status"),)


class StudioBudgetReservation(_Stamped, Base):
    __tablename__ = "studio_budget_reservations"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    job_id: Mapped[str] = mapped_column(ForeignKey("studio_generation_jobs.id"), nullable=False, unique=True)
    amount_fen: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="RESERVED")
    __table_args__ = (CheckConstraint(_in("status", ("RESERVED", "SETTLED", "RELEASED")), name="ck_studio_resv_status"),
                      CheckConstraint("amount_fen > 0", name="ck_studio_resv_amount"),
                      Index("ix_studio_resv_campaign", "campaign_id", "status"))


class StudioCostLedger(_Stamped, Base):
    """Append-only. Corrections are new ADJUSTMENT rows; nothing is ever overwritten."""
    __tablename__ = "studio_cost_ledger"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    job_id: Mapped[str] = mapped_column(ForeignKey("studio_generation_jobs.id"), nullable=False)
    entry_type: Mapped[str] = mapped_column(Text, nullable=False)
    amount_fen: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_id: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[str] = mapped_column(Text, nullable=False)
    external_reference: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (CheckConstraint(_in("entry_type", ("SETTLEMENT", "ADJUSTMENT")), name="ck_studio_ledger_type"),
                      UniqueConstraint("job_id", "external_reference", name="uq_studio_ledger_ref"),
                      Index("ix_studio_ledger_campaign", "campaign_id"))


# --------------------------------------------------------------------------- m5: QA, rework, selection, EDL, delivery
QA_VERDICTS = ("PENDING", "PASSED", "FAILED", "BLOCKED", "NEEDS_INPUT")
REWORK_KINDS = ("REGENERATE", "COMPOSITE_L0", "ESCALATION")
REWORK_STATUSES = ("OPEN", "GENERATING", "DONE", "BLOCKED", "DECIDED")
DELIVERY_STATUSES = ("RENDERED", "FAILED", "G4_PENDING", "G4_REJECTED", "FINAL")


class StudioQaRun(_Stamped, Base):
    """One QA evaluation of one exact clip (hash). Evidence columns are immutable; verdict columns are written once by the service."""
    __tablename__ = "studio_qa_runs"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    shot_id: Mapped[str] = mapped_column(ForeignKey("studio_shots.id"), nullable=False)
    generation_record_id: Mapped[str] = mapped_column(Text, nullable=False)
    round_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parent_qa_run_id: Mapped[str | None] = mapped_column(Text)
    derived_from_json: Mapped[str | None] = mapped_column(Text)
    media_key: Mapped[str] = mapped_column(Text, nullable=False)
    media_hash: Mapped[str] = mapped_column(Text, nullable=False)
    spec_json: Mapped[str] = mapped_column(Text, nullable=False)
    spec_hash: Mapped[str] = mapped_column(Text, nullable=False)
    checks_json: Mapped[str] = mapped_column(Text, nullable=False)
    frames_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="AWAITING_AGENT")
    verdict: Mapped[str] = mapped_column(Text, nullable=False, default="PENDING")
    dimensions_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    findings_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    scores_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    a9_task_id: Mapped[str | None] = mapped_column(Text)
    a9_artifact_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    rework_plan_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    completed_at: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (CheckConstraint(_in("verdict", QA_VERDICTS), name="ck_studio_qa_verdict"),
                      Index("ix_studio_qa_shot", "shot_id", "created_at"))


class StudioQaAnnotation(_Stamped, Base):
    """Timeline annotation by a person in the Quality Lab (append-only)."""
    __tablename__ = "studio_qa_annotations"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    qa_run_id: Mapped[str] = mapped_column(ForeignKey("studio_qa_runs.id"), nullable=False)
    t_start_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    t_end_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    dimension: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    author_id: Mapped[str] = mapped_column(Text, nullable=False)


class StudioRework(_Stamped, Base):
    """Targeted rework of one shot. Automatic rounds are capped at two per shot; the third failure becomes an ESCALATION."""
    __tablename__ = "studio_reworks"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    shot_id: Mapped[str] = mapped_column(ForeignKey("studio_shots.id"), nullable=False)
    qa_run_id: Mapped[str] = mapped_column(ForeignKey("studio_qa_runs.id"), nullable=False)
    round_no: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    auto: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="OPEN")
    parent_task_id: Mapped[str | None] = mapped_column(Text)
    revision_reason: Mapped[str] = mapped_column(Text, nullable=False)
    affected_json: Mapped[str] = mapped_column(Text, nullable=False)
    job_id: Mapped[str | None] = mapped_column(Text)
    reservation_id: Mapped[str | None] = mapped_column(Text)
    result_qa_run_id: Mapped[str | None] = mapped_column(Text)
    decision: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(Text)
    decision_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("qa_run_id", "kind", name="uq_studio_rework_qa"),
                      CheckConstraint(_in("kind", REWORK_KINDS), name="ck_studio_rework_kind"),
                      CheckConstraint(_in("status", REWORK_STATUSES), name="ck_studio_rework_status"))


class StudioShotSelection(_Stamped, Base):
    """Which exact clip represents a shot in the cut (append-only; the newest row wins)."""
    __tablename__ = "studio_shot_selections"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    shot_id: Mapped[str] = mapped_column(ForeignKey("studio_shots.id"), nullable=False)
    qa_run_id: Mapped[str] = mapped_column(ForeignKey("studio_qa_runs.id"), nullable=False)
    generation_record_id: Mapped[str] = mapped_column(Text, nullable=False)
    media_hash: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    selected_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (CheckConstraint(_in("mode", ("PASS", "WAIVER")), name="ck_studio_selection_mode"),
                      Index("ix_studio_selection_shot", "shot_id", "created_at"))


class StudioEdl(_Stamped, Base):
    __tablename__ = "studio_edls"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_json: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (UniqueConstraint("campaign_id", "version_no", name="uq_studio_edl_version"),)


class StudioDelivery(_Stamped, Base):
    """A rendered cut. Everything that defines the file is immutable; only the approval status moves."""
    __tablename__ = "studio_deliveries"
    workspace_id: Mapped[str] = mapped_column(ForeignKey("studio_workspaces.id"), nullable=False)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("studio_campaigns.id"), nullable=False)
    edl_id: Mapped[str] = mapped_column(ForeignKey("studio_edls.id"), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    error_code: Mapped[str | None] = mapped_column(Text)
    output_key: Mapped[str | None] = mapped_column(Text)
    final_hash: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    probe_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    label_gate_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    manifest_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    manifest_hash: Mapped[str | None] = mapped_column(Text)
    g4_request_id: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    finalized_by: Mapped[str | None] = mapped_column(Text)
    finalized_at: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (CheckConstraint(_in("status", DELIVERY_STATUSES), name="ck_studio_delivery_status"),
                      Index("ix_studio_delivery_campaign", "campaign_id", "created_at"))
