"""Studio HTTP API (/api/studio/v1). Resources are always filtered by the caller's Workspace."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.v2.persistence import require_v2_persistence
from app.core.config import Settings, get_settings
from app.studio.db import create_studio_database
from app.studio import approvals, assets, campaigns, identity, pipelines, prompt_runtime
from app.studio.agents import gateway as llm_gateway
from app.studio.agents import orchestrator, registry, runtime as agent_runtime
from app.studio.generation import adapters as gen_adapters
from app.studio.generation import ingest as gen_ingest
from app.studio.generation import service as gen_service
from app.studio.shots import service as shots_service
from app.studio.models import StudioCampaign, StudioLlmProfile
from app.studio.temporal.client import Starter, TemporalStarter
from app.studio.core import Principal, authenticate, run_idempotent
from app.studio.errors import StudioError
from app.studio.storage import ObjectStorage, storage_from_environment

router = APIRouter(prefix="/api/studio/v1", tags=["studio"], dependencies=[Depends(require_v2_persistence)])


@dataclass
class Ctx:
    s: Session
    p: Principal
    storage: ObjectStorage
    idem: str | None


def _storage(settings: Settings) -> ObjectStorage:
    return storage_from_environment(settings.media_data_dir / "studio")


def _secret(settings: Settings) -> str:
    import os
    return os.getenv("STUDIO_UPLOAD_SECRET") or ("studio-local-" + str(settings.media_data_dir.resolve()))


def _session(settings: Settings) -> Iterator[Session]:
    database = create_studio_database(settings.media_data_dir)
    try:
        with database.session_factory() as session:
            with session.begin():
                yield session
    finally:
        database.dispose()


def anon(settings: Settings = Depends(get_settings)) -> Iterator[Session]:
    yield from _session(settings)


def ctx(
    settings: Settings = Depends(get_settings),
    authorization: str | None = Header(default=None),
    x_workspace_id: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None),
) -> Iterator[Ctx]:
    for session in _session(settings):
        principal = authenticate(session, authorization, x_workspace_id)
        yield Ctx(session, principal, _storage(settings), idempotency_key)


def install_error_handlers(application: Any) -> None:
    @application.exception_handler(StudioError)
    async def _studio_error(request: Request, error: StudioError) -> JSONResponse:
        trace = request.headers.get("x-trace-id") or request.headers.get("x-request-id") or "studio-" + __import__("uuid").uuid4().hex
        return JSONResponse(status_code=error.status, content={"error": {
            "code": error.code, "message": error.message, "details": error.details, "trace_id": trace}})


# ------------------------------------------------------------------ schemas
class BootstrapBody(BaseModel):
    workspace_name: str = Field(min_length=1)
    slug: str = Field(pattern=r"^[a-z0-9-]{2,40}$")
    email: str
    display_name: str


class MemberBody(BaseModel):
    email: str
    display_name: str
    role: str
    kind: str = "HUMAN"


class CampaignBody(BaseModel):
    name: str = Field(min_length=1)
    brief: dict[str, Any]
    budget_limit_fen: int | None = None
    canvas_workflow_id: str | None = None


class UploadInit(BaseModel):
    filename: str
    mime: str
    size: int
    campaign_id: str | None = None
    purpose: dict[str, Any]


class WorkOrderBody(BaseModel):
    campaign_id: str
    asset_type: str
    operation: str = "CREATE"
    asset_id: str | None = None
    requirements: dict[str, Any] = {}
    required_panels: list[str] | None = None
    input_refs: list[dict[str, str]] | None = None
    reuse_policy: str = "RULES"
    prompt_review_policy: str = "REVIEW_REQUIRED"
    generation_profile_id: str | None = None
    acceptance_policy_id: str | None = None
    budget_reservation: dict[str, Any] | None = None
    depends_on: list[str] | None = None
    specialist_agent: str | None = None


class CompileWorkOrderPromptBody(BaseModel):
    template_id: str
    template_version: int = 1
    template: str
    bible_version_ids: list[str] = []
    panel_plan: list[dict[str, Any]] | None = None
    extra_variables: dict[str, Any] = {}
    required_fields: list[str] = []
    forbidden_terms: list[str] = []
    risk_level: str = "LOW"
    protected_domains_touched: list[str] = []
    review_policy_override: str | None = None


class ArtworkManifestBody(BaseModel):
    label_source: str = "L0"
    key_texts: list[str] = []
    logos: list[dict[str, Any]] = []
    barcodes: list[str] = []
    regions: list[dict[str, Any]] = []
    source_fact_grade: str = "L0_OFFICIAL"


class ParseProductUploadBody(BaseModel):
    source_type: str = "L0_ARTWORK"
    declared_facts: list[dict[str, Any]] = []


class ValidateAssetBody(BaseModel):
    require_poc_coverage: bool = False
    require_material_atlas: bool = False


class ValidateProductActionBody(BaseModel):
    product_bible: dict[str, Any]
    action_id: str
    state_from: str
    state_to: str
    physical_params: dict[str, Any] = {}


class FulfillBody(BaseModel):
    upload_ids: dict[str, str]
    compat: dict[str, Any] | None = None
    rights: dict[str, Any] | None = None
    material_states: dict[str, str] | None = None


class ExtraAngleBody(BaseModel):
    campaign_id: str
    angle_name: str
    upload_id: str | None = None
    compat: dict[str, Any] | None = None


class RightsBody(BaseModel):
    status: str
    owner: str | None = None
    license_type: str | None = None
    allowed_use: list[str] | None = None
    territory: list[str] | None = None
    expires_at: str | None = None
    evidence_uri: str | None = None


class PromptBuild(BaseModel):
    template_id: str
    template_version: int = 1
    template: str
    variables: dict[str, Any] = {}
    references: list[dict[str, Any]] = []
    work_order_id: str | None = None


class PromptReviewBody(BaseModel):
    prompt_hash: str
    decision: str
    reason: str = ""


class PromptRevise(BaseModel):
    body: str


class ApprovalCreate(BaseModel):
    gate_code: str
    artifact_type: str
    artifact_version_id: str
    campaign_id: str | None = None
    lock_on_approval: bool = False
    external: dict[str, str] | None = None


class DecisionBody(BaseModel):
    decision: str
    artifact_version_id: str
    content_hash: str
    comment: str = ""


class BibleBody(BaseModel):
    bible_type: str
    key: str
    content: dict[str, Any]
    campaign_id: str | None = None


# ------------------------------------------------------------------ identity
@router.post("/bootstrap", status_code=201)
def bootstrap(body: BootstrapBody, s: Session = Depends(anon)) -> dict[str, Any]:
    return identity.bootstrap(s, workspace_name=body.workspace_name, slug=body.slug, email=body.email, display_name=body.display_name)


class WorkspaceBody(BaseModel):
    workspace_name: str = Field(min_length=1)
    slug: str = Field(pattern=r"^[a-z0-9-]{2,40}$")


@router.post("/workspaces", status_code=201)
def create_workspace(body: WorkspaceBody, authorization: str | None = Header(default=None), s: Session = Depends(anon)) -> dict[str, Any]:
    from app.studio.core import user_id_from_token
    return identity.create_workspace(s, user_id_from_token(s, authorization), workspace_name=body.workspace_name, slug=body.slug)


class UpdateMemberBody(BaseModel):
    role: str | None = None
    status: str | None = None


@router.post("/members", status_code=201)
def add_member(body: MemberBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return identity.add_member(c.s, c.p, email=body.email, display_name=body.display_name, role=body.role, kind=body.kind)


@router.get("/members")
def members(c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return identity.list_members(c.s, c.p)


@router.patch("/members/{user_id}")
def update_member(user_id: str, body: UpdateMemberBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return identity.update_member(c.s, c.p, user_id, role=body.role, status=body.status)


@router.delete("/members/{user_id}")
def remove_member(user_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return identity.remove_member(c.s, c.p, user_id)


@router.post("/members/{user_id}/rotate-token")
def rotate_member_token(user_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return identity.rotate_member_token(c.s, c.p, user_id)


@router.delete("/tokens/current")
def revoke_current_token(authorization: str | None = Header(default=None), c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return identity.revoke_session(c.s, c.p, authorization)


@router.get("/roles")
def roles(c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return identity.list_roles(c.p)


@router.get("/me")
def me(c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return identity.me(c.s, c.p)


# ------------------------------------------------------------------ campaigns
@router.post("/campaigns", status_code=201)
def create_campaign(body: CampaignBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return run_idempotent(c.s, c.p, c.idem, body.model_dump(), lambda: campaigns.create_campaign(
        c.s, c.p, name=body.name, brief=body.brief, budget_limit_fen=body.budget_limit_fen, canvas_workflow_id=body.canvas_workflow_id))


@router.get("/campaigns")
def list_campaigns(c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return campaigns.list_campaigns(c.s, c.p)


@router.get("/campaigns/{campaign_id}")
def get_campaign(campaign_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return campaigns.get_campaign(c.s, c.p, campaign_id)


class PilotEffortBody(BaseModel):
    role: str = Field(min_length=1)
    stage: str = Field(min_length=1)
    minutes: int = Field(gt=0)
    note: str = ""


class PilotEvaluationBody(BaseModel):
    verdict: str = Field(min_length=1)
    score: int = Field(ge=1, le=5)
    note: str = ""


@router.get("/campaigns/{campaign_id}/pilot-report")
def get_pilot_report(campaign_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return campaigns.pilot_report(c.s, c.p, campaign_id)


@router.post("/campaigns/{campaign_id}/pilot-effort", status_code=201)
def post_pilot_effort(campaign_id: str, body: PilotEffortBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return campaigns.record_pilot_effort(c.s, c.p, campaign_id, **body.model_dump())


@router.post("/campaigns/{campaign_id}/pilot-evaluation", status_code=201)
def post_pilot_evaluation(campaign_id: str, body: PilotEvaluationBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return campaigns.record_pilot_evaluation(c.s, c.p, campaign_id, **body.model_dump())


@router.put("/campaigns/{campaign_id}/brief")
def put_brief(campaign_id: str, brief: dict[str, Any], c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return campaigns.update_brief(c.s, c.p, campaign_id, brief)


@router.put("/campaigns/{campaign_id}/canvas/{workflow_id}")
def link_canvas(campaign_id: str, workflow_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return campaigns.link_canvas(c.s, c.p, campaign_id, workflow_id)


@router.get("/dashboard")
def dashboard(c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return campaigns.dashboard(c.s, c.p)


# ------------------------------------------------------------------ uploads
@router.post("/uploads/init", status_code=201)
def upload_init(body: UploadInit, settings: Settings = Depends(get_settings), c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.init_upload(c.s, c.p, _secret(settings), filename=body.filename, mime=body.mime, size=body.size,
                              purpose=body.purpose, campaign_id=body.campaign_id)


@router.put("/uploads/{upload_id}/content")
async def upload_content(upload_id: str, request: Request, expires: str, sig: str, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """Signed direct upload target; authorization is the HMAC signature, not a bearer token."""
    data = await request.body()
    with contextlib.contextmanager(lambda: _session(settings))() as session:
        return assets.receive_upload_content(session, _storage(settings), _secret(settings), upload_id, expires, sig, data)


@router.post("/uploads/{upload_id}/complete")
def upload_complete(upload_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.complete_upload(c.s, c.p, c.storage, upload_id)


@router.get("/uploads/{upload_id}")
def upload_get(upload_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    from app.studio.core import get_scoped
    from app.studio.models import StudioUpload
    c.p.require("read")
    return assets.upload_dict(get_scoped(c.s, StudioUpload, c.p, upload_id, "UPLOAD_NOT_FOUND"))


# ------------------------------------------------------------------ assets
@router.get("/assets")
def list_assets(asset_type: str | None = None, campaign_id: str | None = None, cursor: str | None = None,
                limit: int = Query(50, ge=1, le=200), c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.list_assets(c.s, c.p, asset_type=asset_type, campaign_id=campaign_id, cursor=cursor, limit=limit)


@router.get("/assets/work-orders")
def list_work_orders(campaign_id: str | None = None, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return assets.list_work_orders(c.s, c.p, campaign_id=campaign_id)


@router.get("/assets/{asset_id}")
def get_asset(asset_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.get_asset(c.s, c.p, asset_id)


@router.get("/assets/{asset_id}/versions")
def list_versions(asset_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return assets.get_asset(c.s, c.p, asset_id)["versions"]


@router.get("/assets/{asset_id}/versions/{version_id}")
def get_version(asset_id: str, version_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.get_version(c.s, c.p, asset_id, version_id)


@router.get("/assets/{asset_id}/versions/{version_id}/panels")
def get_panels(asset_id: str, version_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return assets.get_version(c.s, c.p, asset_id, version_id)["panels"]


@router.get("/panels/{panel_id}/content")
def panel_content(panel_id: str, c: Ctx = Depends(ctx)) -> Response:
    data, mime = assets.read_panel_bytes(c.s, c.p, c.storage, panel_id)
    return Response(content=data, media_type=mime, headers={"Cache-Control": "private, max-age=31536000, immutable"})


@router.get("/assets/{asset_id}/usages")
def usages(asset_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return assets.list_usages(c.s, c.p, asset_id)


@router.get("/assets/{asset_id}/impacts")
def impacts(asset_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return assets.list_impacts(c.s, c.p, asset_id)


class MaterialStateBody(BaseModel):
    state_kind: str = Field(min_length=1)
    upload_id: str = Field(min_length=1)
    panel_code: str | None = None


@router.post("/assets/{asset_id}/material-states", status_code=201)
def add_material_state(asset_id: str, body: MaterialStateBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.add_material_state_version(
        c.s, c.p, c.storage, asset_id, state_kind=body.state_kind, upload_id=body.upload_id, panel_code=body.panel_code
    )


@router.post("/assets/{asset_id}/extra-angles", status_code=201)
def extra_angle(asset_id: str, body: ExtraAngleBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    """Open an EXTRA_ANGLE work order (operation=ADD_PANELS) whose parent is the exact current version of the source asset."""

    source = assets.get_asset(c.s, c.p, asset_id)
    if not source["current_version_id"]:
        raise StudioError("ASSET_HAS_NO_VERSION", "Source asset has no version.", 409)
    return assets.create_work_order(c.s, c.p, campaign_id=body.campaign_id, asset_type="EXTRA_ANGLE", operation="ADD_PANELS",
                                    input_refs=[{"asset_id": asset_id, "version_id": source["current_version_id"]}],
                                    requirements={"name": body.angle_name, "parent_refs": [{"asset_id": asset_id, "version_id": source["current_version_id"]}],
                                                  "parent_asset_id": asset_id, "compat": body.compat or {}}, idempotency_key=c.idem)


@router.put("/assets/versions/{version_id}/rights")
def put_rights(version_id: str, body: RightsBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.set_rights(c.s, c.p, version_id, **body.model_dump())


@router.post("/assets/versions/{version_id}/validate")
def validate_version(version_id: str, body: ValidateAssetBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return pipelines.validate_asset_version(
        c.s, c.p, c.storage, version_id,
        require_poc_coverage=body.require_poc_coverage,
        require_material_atlas=body.require_material_atlas,
    )


@router.put("/assets/versions/{version_id}/artwork-manifest")
def put_artwork_manifest(version_id: str, body: ArtworkManifestBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return pipelines.save_artwork_manifest(c.s, c.p, version_id, **body.model_dump())


@router.post("/uploads/{upload_id}/parse-product")
def parse_product_upload(upload_id: str, body: ParseProductUploadBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    from app.studio.core import get_scoped
    from app.studio.models import StudioUpload

    c.p.require("read")
    up = get_scoped(c.s, StudioUpload, c.p, upload_id, "UPLOAD_NOT_FOUND")
    data = c.storage.get(up.storage_key)
    return pipelines.parse_product_upload(data, source_type=body.source_type, declared_facts=body.declared_facts)


@router.post("/product-actions/validate")
def validate_product_action(body: ValidateProductActionBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    c.p.require("read")
    return pipelines.validate_product_action(
        body.product_bible,
        action_id=body.action_id,
        state_from=body.state_from,
        state_to=body.state_to,
        physical_params=body.physical_params,
    )


@router.post("/assets/versions/{version_id}/release-lock")
def release_lock(version_id: str, reason: str = Query(min_length=1), c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return approvals.release_lock(c.s, c.p, version_id, reason)


# ------------------------------------------------------------------ work orders
@router.post("/assets/work-orders", status_code=201)
def create_work_order(body: WorkOrderBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.create_work_order(
        c.s, c.p, campaign_id=body.campaign_id, asset_type=body.asset_type, operation=body.operation,
        asset_id=body.asset_id, requirements=body.requirements, required_panels=body.required_panels,
        input_refs=body.input_refs, reuse_policy=body.reuse_policy, prompt_review_policy=body.prompt_review_policy,
        generation_profile_id=body.generation_profile_id, acceptance_policy_id=body.acceptance_policy_id,
        budget_reservation=body.budget_reservation, depends_on=body.depends_on,
        specialist_agent=body.specialist_agent, idempotency_key=c.idem,
    )


@router.post("/assets/work-orders/{work_order_id}/compile-prompt", status_code=201)
def compile_work_order_prompt(work_order_id: str, body: CompileWorkOrderPromptBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return prompt_runtime.compile_work_order_prompt(c.s, c.p, c.storage, work_order_id, **body.model_dump())


@router.get("/assets/work-orders/{work_order_id}")
def get_work_order(work_order_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.get_work_order(c.s, c.p, work_order_id)


@router.post("/assets/work-orders/{work_order_id}/reuse-check")
def reuse_check(work_order_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.reuse_check(c.s, c.p, work_order_id)


@router.post("/assets/work-orders/{work_order_id}/confirm-reuse")
def confirm_reuse(work_order_id: str, asset_version_id: str = Query(), c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.confirm_reuse(c.s, c.p, work_order_id, asset_version_id)


@router.post("/assets/work-orders/{work_order_id}/fulfill")
def fulfill(work_order_id: str, body: FulfillBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.fulfill_work_order(c.s, c.p, c.storage, work_order_id, body.upload_ids, body.compat, body.rights, body.material_states)


# ------------------------------------------------------------------ prompts
@router.post("/prompts/build", status_code=201)
def prompt_build(body: PromptBuild, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return approvals.build_prompt(c.s, c.p, template_id=body.template_id, template_version=body.template_version, template=body.template,
                                  variables=body.variables, references=body.references, work_order_id=body.work_order_id)


@router.get("/prompts/{prompt_id}")
def prompt_get(prompt_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return approvals.get_prompt(c.s, c.p, prompt_id)


@router.post("/prompts/{prompt_id}/reviews", status_code=201)
def prompt_review(prompt_id: str, body: PromptReviewBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return approvals.review_prompt(c.s, c.p, prompt_id, prompt_hash=body.prompt_hash, decision=body.decision, reason=body.reason)


@router.post("/prompts/{prompt_id}/revisions", status_code=201)
def prompt_revise(prompt_id: str, body: PromptRevise, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return approvals.revise_prompt(c.s, c.p, prompt_id, body=body.body)


# ------------------------------------------------------------------ approvals
@router.post("/approvals", status_code=201)
def approval_create(body: ApprovalCreate, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return approvals.request_approval(c.s, c.p, gate_code=body.gate_code, artifact_type=body.artifact_type,
                                      artifact_version_id=body.artifact_version_id, campaign_id=body.campaign_id,
                                      lock_on_approval=body.lock_on_approval, external=body.external)


@router.get("/approvals")
def approval_list(status: str | None = None, gate: str | None = None, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return approvals.list_approvals(c.s, c.p, status, gate)


@router.get("/approvals/{approval_id}")
def approval_get(approval_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return approvals.get_approval(c.s, c.p, approval_id)


@router.post("/approvals/{approval_id}/decisions", status_code=201)
def approval_decide(approval_id: str, body: DecisionBody, background: BackgroundTasks, request: Request, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    result = approvals.decide(c.s, c.p, approval_id, decision=body.decision, artifact_version_id=body.artifact_version_id,
                              content_hash=body.content_hash, comment=body.comment)
    if result.get("campaign_id"):
        background.add_task(_starter(request).signal, result["campaign_id"], "approval_decided", approval_id)
    return result


# ------------------------------------------------------------------ bibles & brand
@router.post("/bibles", status_code=201)
def bible_create(body: BibleBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return campaigns.create_bible_version(c.s, c.p, bible_type=body.bible_type, key=body.key, content=body.content, campaign_id=body.campaign_id)


@router.get("/bibles")
def bible_list(bible_type: str | None = None, campaign_id: str | None = None, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return campaigns.list_bibles(c.s, c.p, bible_type, campaign_id)


@router.get("/bibles/{bible_id}")
def bible_get(bible_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return campaigns.get_bible(c.s, c.p, bible_id)


@router.put("/brand-profile")
def brand_put(content: dict[str, Any], c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return campaigns.put_brand_profile(c.s, c.p, content)


@router.get("/brand-profile")
def brand_get(c: Ctx = Depends(ctx)) -> dict[str, Any] | None:
    return campaigns.get_brand_profile(c.s, c.p)


# ------------------------------------------------------------------ agents (m2)
def _starter(request: Request) -> Starter:
    return getattr(request.app.state, "studio_starter", None) or TemporalStarter()


class AgentTaskBody(BaseModel):
    agent_id: str
    task_type: str
    params: dict[str, Any] = {}
    depends_on: list[str] = []
    idempotency_key: str = Field(min_length=1)


class LlmProfileBody(BaseModel):
    name: str = Field(min_length=1)
    preset: str
    base_url: str
    model: str
    secret_ref: str | None = None
    price_in_fen_per_mtok: int = Field(default=0, ge=0)
    price_out_fen_per_mtok: int = Field(default=0, ge=0)
    params: dict[str, Any] = {}
    is_workspace_default: bool = False
    fallback_profile_id: str | None = None


class SelectionBody(BaseModel):
    treatment_id: str


@router.get("/agents")
def agents_list(c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return registry.list_definitions(c.s, c.p)


@router.get("/campaigns/{campaign_id}/bindings")
def campaign_bindings(campaign_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    c.p.require("read")
    from app.studio.core import get_scoped
    return registry.list_bindings(c.s, c.p, get_scoped(c.s, StudioCampaign, c.p, campaign_id, "CAMPAIGN_NOT_FOUND"))


@router.post("/campaigns/{campaign_id}/agent-tasks", status_code=201)
def agent_task_create(campaign_id: str, body: AgentTaskBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return agent_runtime.create_task(c.s, c.p, campaign_id=campaign_id, agent_id=body.agent_id, task_type=body.task_type, params=body.params,
                                     depends_on=[(x, None) for x in body.depends_on], idempotency_key=body.idempotency_key, stage="MANUAL")


@router.get("/campaigns/{campaign_id}/agent-tasks")
def agent_task_list(campaign_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return agent_runtime.list_tasks(c.s, c.p, campaign_id)


@router.get("/agent-tasks/{task_id}")
def agent_task_get(task_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return agent_runtime.get_task(c.s, c.p, task_id)


@router.get("/agent-tasks/{task_id}/runs")
def agent_task_runs(task_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return agent_runtime.list_runs(c.s, c.p, task_id)


@router.post("/agent-tasks/{task_id}/retry")
def agent_task_retry(task_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return agent_runtime.retry_task(c.s, c.p, task_id)


@router.post("/agent-tasks/{task_id}/cancel")
def agent_task_cancel(task_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return agent_runtime.cancel_task(c.s, c.p, task_id)


@router.get("/artifacts/{artifact_id}")
def artifact_get(artifact_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return agent_runtime.get_artifact(c.s, c.p, artifact_id)


@router.get("/campaigns/{campaign_id}/artifacts")
def artifact_list(campaign_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    from sqlalchemy import select
    from app.studio.core import get_scoped
    c.p.require("read")
    get_scoped(c.s, StudioCampaign, c.p, campaign_id, "CAMPAIGN_NOT_FOUND")
    from app.studio.models import StudioArtifact
    rows = c.s.scalars(select(StudioArtifact).where(StudioArtifact.campaign_id == campaign_id).order_by(StudioArtifact.created_at, StudioArtifact.id))
    return [agent_runtime.artifact_dict(r, with_content=False) for r in rows]


@router.get("/campaigns/{campaign_id}/pipeline")
def campaign_pipeline(campaign_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    import json
    from sqlalchemy import select
    from app.studio.core import get_scoped
    from app.studio.models import StudioWorkflowRun
    c.p.require("read")
    get_scoped(c.s, StudioCampaign, c.p, campaign_id, "CAMPAIGN_NOT_FOUND")
    flow = c.s.scalar(select(StudioWorkflowRun).where(StudioWorkflowRun.campaign_id == campaign_id, StudioWorkflowRun.workflow_type == "CampaignWorkflow"))
    return {"campaign_id": campaign_id, "workflow": None if flow is None else {"workflow_id": flow.workflow_id, "stage": flow.stage, "status": flow.status, "state": json.loads(flow.state_json)},
            "tasks": agent_runtime.list_tasks(c.s, c.p, campaign_id)}


class PipelineAdvanceBody(BaseModel):
    mode: str = "live"  # "live" | "mock"
    max_steps: int = 12


@router.post("/campaigns/{campaign_id}/pipeline/advance")
def campaign_pipeline_advance(
    campaign_id: str,
    body: PipelineAdvanceBody | None = None,
    c: Ctx = Depends(ctx),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    import json

    from sqlalchemy import select

    from app.studio.agents.local_runner import advance_local
    from app.studio.agents.service import make_sessions
    from app.studio.core import get_scoped
    from app.studio.models import StudioWorkflowRun

    c.p.require("write")
    get_scoped(c.s, StudioCampaign, c.p, campaign_id, "CAMPAIGN_NOT_FOUND")
    req = body or PipelineAdvanceBody()
    sessions = make_sessions(settings)
    result = advance_local(sessions, campaign_id, mode=req.mode, max_steps=req.max_steps)
    with sessions() as s:
        flow = s.scalar(select(StudioWorkflowRun).where(StudioWorkflowRun.campaign_id == campaign_id, StudioWorkflowRun.workflow_type == "CampaignWorkflow"))
        pipe = {
            "campaign_id": campaign_id,
            "workflow": None if flow is None else {"workflow_id": flow.workflow_id, "stage": flow.stage, "status": flow.status, "state": json.loads(flow.state_json)},
            "tasks": agent_runtime.list_tasks(s, c.p, campaign_id),
        }
    return {
        **result,
        "pipeline": pipe,
    }


@router.post("/campaigns/{campaign_id}/start", status_code=202)
def campaign_start(campaign_id: str, request: Request, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    c.p.require("write")
    from app.studio.core import get_scoped
    get_scoped(c.s, StudioCampaign, c.p, campaign_id, "CAMPAIGN_NOT_FOUND")
    starter = _starter(request)
    workflow_id = starter.start(campaign_id)
    orchestrator._flow(c.s, c.s.get(StudioCampaign, campaign_id))
    return {"campaign_id": campaign_id, "workflow_id": workflow_id}


@router.post("/campaigns/{campaign_id}/treatment-selection", status_code=201)
def treatment_selection(campaign_id: str, body: SelectionBody, background: BackgroundTasks, request: Request, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    result = orchestrator.submit_treatment_selection(c.s, c.p, campaign_id, treatment_id=body.treatment_id)
    background.add_task(_starter(request).signal, campaign_id, "treatment_selected", result["artifact"]["id"])
    return result


@router.post("/campaigns/{campaign_id}/shots/start", status_code=202)
def shots_start(campaign_id: str, request: Request, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    result = orchestrator.request_shots(c.s, c.p, campaign_id)
    started = False
    try:
        _starter(request).start(campaign_id)
        started = True
    except StudioError as error:
        if error.code != "TEMPORAL_NOT_CONFIGURED":
            raise
    return {**result, "workflow_started": started}


@router.get("/campaigns/{campaign_id}/scenes")
def scenes(campaign_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return shots_service.list_scenes(c.s, c.p, campaign_id)


@router.get("/campaigns/{campaign_id}/shots")
def shots(campaign_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return shots_service.list_shots(c.s, c.p, campaign_id)


@router.get("/shot-packages/{package_id}")
def shot_package(package_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return shots_service.get_package(c.s, c.p, package_id)


@router.post("/shot-packages/{package_id}/resolve")
def shot_resolve(package_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return shots_service.resolve_references(c.s, c.p, package_id)


@router.post("/shot-packages/{package_id}/g2", status_code=201)
def shot_g2(package_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return shots_service.request_g2(c.s, c.p, package_id)


@router.post("/shot-packages/{package_id}/compile", status_code=201)
def shot_compile(package_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return shots_service.compile_prompt(c.s, c.p, package_id)


@router.post("/compiled-prompts/{compiled_id}/g3", status_code=201)
def compiled_g3(compiled_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return shots_service.request_g3(c.s, c.p, compiled_id)


@router.get("/llm-profiles")
def llm_profiles(c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    from sqlalchemy import select
    c.p.require("read")
    rows = c.s.scalars(select(StudioLlmProfile).where(StudioLlmProfile.workspace_id == c.p.workspace_id).order_by(StudioLlmProfile.name))
    return [llm_gateway.profile_view(r) for r in rows]


@router.post("/llm-profiles", status_code=201)
def llm_profile_create(body: LlmProfileBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    c.p.require("admin")
    row = llm_gateway.put_profile(c.s, c.p.workspace_id, name=body.name, preset=body.preset, base_url=body.base_url, model=body.model,
                                  secret_ref=body.secret_ref, price_in=body.price_in_fen_per_mtok, price_out=body.price_out_fen_per_mtok,
                                  params=body.params, is_default=body.is_workspace_default, fallback_profile_id=body.fallback_profile_id)
    return llm_gateway.profile_view(row)


# ------------------------------------------------------------------ m4: generation, budget, webhooks
class CapabilityBody(BaseModel):
    model_id: str | None = None
    model_version: str | None = None
    price_fen: int | None = None
    provider_id: str | None = None
    enabled: bool | None = None
    limits: dict[str, Any] | None = None
    supports_webhook: bool | None = None
    supports_request_key_lookup: bool | None = None


class ShotGenerateBody(BaseModel):
    compiled_prompt_id: str
    capability_code: str = "video.i2v"


class PanelGenerateBody(BaseModel):
    prompt_artifact_id: str
    aspect: str = "3:4"
    capability_code: str = "image.panel"
    panels: list[str] | None = None


class IngestBody(BaseModel):
    rights: dict[str, Any] | None = None
    material_states: dict[str, str] | None = None


class ManualReconcileBody(BaseModel):
    resolution: str
    reason: str
    provider_job_id: str | None = None


class AdjustmentBody(BaseModel):
    amount_fen: int
    reference: str
    note: str = ""


@router.get("/providers/bridge-status")
def providers_bridge_status(c: Ctx = Depends(ctx)) -> dict[str, Any]:
    c.p.require("read")
    from app.studio.adapters.provider_bridge import bridge_status

    return {
        **bridge_status(),
        "capabilities": gen_service.list_capabilities(c.s, c.p),
    }


@router.post("/providers/sync-adcraft")
def providers_sync_adcraft(c: Ctx = Depends(ctx)) -> dict[str, Any]:
    c.p.require("admin")
    from app.studio.adapters.provider_bridge import bridge_status

    st = bridge_status()
    updated = []
    for key in ("image", "video"):
        info = st[key]
        updated.append(
            gen_service.update_capability(
                c.s,
                c.p,
                info["capability_code"],
                {
                    "provider_id": info["provider_id"],
                    "model_id": info["model_id"],
                    "price_fen": info["default_price_fen"],
                    "enabled": True,
                    "supports_request_key_lookup": True,
                },
            )
        )
    return {"media_mode": st["media_mode"], "capabilities": updated}


@router.post("/campaigns/{campaign_id}/generation-jobs/tick")
def generation_jobs_tick(campaign_id: str, steps: int = 3, c: Ctx = Depends(ctx), settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    c.p.require("write")
    from sqlalchemy import update as sa_update

    from app.studio.agents.service import make_sessions
    from app.studio.core import get_scoped
    from app.studio.generation import worker as gen_worker
    from app.studio.models import StudioCampaign, StudioGenerationJob

    get_scoped(c.s, StudioCampaign, c.p, campaign_id, "CAMPAIGN_NOT_FOUND")
    sessions = make_sessions(settings)
    bounded = max(1, min(int(steps), 5))
    aggregate: dict[str, int] = {}
    for _ in range(bounded):
        with sessions() as s:
            s.execute(
                sa_update(StudioGenerationJob)
                .where(
                    StudioGenerationJob.workspace_id == c.p.workspace_id,
                    StudioGenerationJob.campaign_id == campaign_id,
                    StudioGenerationJob.status.in_(("BUDGET_RESERVED", "SUBMITTED", "RUNNING", "COLLECTING")),
                )
                .values(next_action_at=gen_service.iso(gen_service.utcnow()))
            )
        counts = gen_worker.run_once(sessions, c.storage, role="all")
        for k, v in counts.items():
            aggregate[k] = aggregate.get(k, 0) + v
    with sessions() as s:
        return {
            "counts": aggregate,
            "budget": gen_service.campaign_budget(s, c.p, campaign_id),
            "jobs": gen_service.list_jobs(s, c.p, campaign_id),
        }


@router.get("/capabilities")
def capabilities(c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return gen_service.list_capabilities(c.s, c.p)


@router.put("/capabilities/{code}")
def capability_update(code: str, body: CapabilityBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return gen_service.update_capability(c.s, c.p, code, body.model_dump(exclude_unset=True))


@router.post("/shots/{shot_id}/generate", status_code=201)
def shot_generate(shot_id: str, body: ShotGenerateBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return gen_service.create_video_job(c.s, c.p, shot_id, compiled_prompt_id=body.compiled_prompt_id, capability_code=body.capability_code)


@router.post("/work-orders/{work_order_id}/generate", status_code=201)
def work_order_generate(work_order_id: str, body: PanelGenerateBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return gen_service.create_panel_jobs(c.s, c.p, work_order_id, prompt_artifact_id=body.prompt_artifact_id, aspect=body.aspect,
                                         capability_code=body.capability_code, panels=body.panels)


@router.post("/work-orders/{work_order_id}/ingest-generated")
def work_order_ingest(work_order_id: str, body: IngestBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return gen_ingest.ingest_generated_panels(c.s, c.p, c.storage, work_order_id, rights=body.rights, material_states=body.material_states)


@router.get("/campaigns/{campaign_id}/generation-jobs")
def generation_jobs(campaign_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return gen_service.list_jobs(c.s, c.p, campaign_id)


@router.get("/campaigns/{campaign_id}/budget")
def campaign_budget(campaign_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return gen_service.campaign_budget(c.s, c.p, campaign_id)


@router.get("/generation-jobs/{job_id}")
def generation_job(job_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return gen_service.get_job(c.s, c.p, job_id)


@router.post("/generation-jobs/{job_id}/cancel")
def generation_cancel(job_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return gen_service.cancel_job(c.s, c.p, job_id)


@router.post("/generation-jobs/{job_id}/manual-reconcile")
def generation_manual_reconcile(job_id: str, body: ManualReconcileBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return gen_service.manual_reconcile(c.s, c.p, job_id, resolution=body.resolution, reason=body.reason, provider_job_id=body.provider_job_id)


@router.post("/generation-jobs/{job_id}/retry-collect")
def generation_retry_collect(job_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return gen_service.retry_collect(c.s, c.p, job_id)


@router.post("/generation-jobs/{job_id}/cost-adjustments", status_code=201)
def generation_adjustment(job_id: str, body: AdjustmentBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return gen_service.add_adjustment(c.s, c.p, job_id, amount_fen=body.amount_fen, reference=body.reference, note=body.note)


WEBHOOK_TOLERANCE_S = 300


@router.post("/webhooks/{provider_id}")
async def provider_webhook(provider_id: str, request: Request, settings: Settings = Depends(get_settings)) -> JSONResponse:
    """Verify (HMAC + timestamp window), de-duplicate by event id, update task status monotonically, never do media work here."""

    import hashlib
    import hmac
    import json
    import time

    secret = gen_adapters.webhook_secret(provider_id)
    if not secret:
        raise StudioError("PROVIDER_NOT_CONFIGURED", "No webhook secret is configured for this provider.", 503)
    body = await request.body()
    timestamp = request.headers.get("x-studio-timestamp", "")
    event_id = request.headers.get("x-studio-event-id", "")
    signature = request.headers.get("x-studio-signature", "")
    expected = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise StudioError("WEBHOOK_SIGNATURE_INVALID", "Signature does not match.", 401)
    try:
        age = abs(time.time() - float(timestamp))
    except ValueError:
        raise StudioError("WEBHOOK_TIMESTAMP_INVALID", "Timestamp is not a number.", 401) from None
    if age > WEBHOOK_TOLERANCE_S:
        raise StudioError("WEBHOOK_REPLAY_WINDOW", "Timestamp is outside the replay window.", 401)
    if not event_id:
        raise StudioError("WEBHOOK_EVENT_ID_REQUIRED", "X-Studio-Event-Id is required.", 400)
    try:
        payload = json.loads(body)
        provider_job_id = str(payload["provider_job_id"])
    except (ValueError, KeyError, TypeError):
        raise StudioError("WEBHOOK_PAYLOAD_INVALID", "Body must be JSON with provider_job_id and status.", 422) from None
    for session in _session(settings):
        outcome = gen_service.provider_events_for_webhook(session, provider_id, event_id=event_id, provider_job_id=provider_job_id, payload=payload)
    return JSONResponse(status_code=200, content=outcome)


# --------------------------------------------------------------------------- m5: QA, Quality Lab, rework, EDL, delivery, ops
from app.studio import ops as studio_ops  # noqa: E402
from app.studio.delivery import service as delivery_service  # noqa: E402
from app.studio.qa import service as qa_service  # noqa: E402


class QaStartBody(BaseModel):
    spec: dict[str, Any] = Field(default_factory=dict)
    job_id: str | None = None


class SelectBody(BaseModel):
    mode: str = "PASS"
    reason: str = ""


class AnnotationBody(BaseModel):
    t_start_ms: int
    t_end_ms: int
    dimension: str
    severity: str = "WARN"
    note: str = ""


class EscalationBody(BaseModel):
    decision: str
    reason: str


@router.post("/shots/{shot_id}/qa-runs", status_code=201)
def qa_start(shot_id: str, body: QaStartBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return qa_service.start_run(c.s, c.p, c.storage, shot_id, spec=body.spec, job_id=body.job_id)


@router.get("/shots/{shot_id}/qa-runs")
def qa_list(shot_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return qa_service.list_runs(c.s, c.p, shot_id)


@router.get("/qa-runs/{qa_run_id}")
def qa_get(qa_run_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return qa_service.get_run(c.s, c.p, qa_run_id)


@router.post("/qa-runs/{qa_run_id}/complete")
def qa_complete(qa_run_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    c.p.require("write")
    return qa_service.complete_run(c.s, qa_run_id, c.p)


@router.get("/qa-runs/{qa_run_id}/frames/{frame_id}")
def qa_frame(qa_run_id: str, frame_id: str, c: Ctx = Depends(ctx)) -> Response:
    return Response(content=qa_service.frame_bytes(c.s, c.p, c.storage, qa_run_id, frame_id), media_type="image/png")


@router.get("/qa-runs/{qa_run_id}/media")
def qa_media(qa_run_id: str, c: Ctx = Depends(ctx)) -> Response:
    return Response(content=qa_service.media_bytes(c.s, c.p, c.storage, qa_run_id), media_type="video/mp4")


@router.post("/qa-runs/{qa_run_id}/annotations", status_code=201)
def qa_annotate(qa_run_id: str, body: AnnotationBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return delivery_service.add_annotation(c.s, c.p, qa_run_id, **body.model_dump())


@router.get("/qa-runs/{qa_run_id}/annotations")
def qa_annotations(qa_run_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return qa_service.list_annotations(c.s, c.p, qa_run_id)


@router.post("/qa-runs/{qa_run_id}/rework", status_code=201)
def qa_rework(qa_run_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return qa_service.trigger_rework(c.s, c.p, c.storage, qa_run_id)


@router.post("/qa-runs/{qa_run_id}/manual-rework", status_code=201)
def qa_manual_rework(qa_run_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return qa_service.manual_rework(c.s, c.p, c.storage, qa_run_id)


@router.post("/reworks/{rework_id}/continue")
def rework_continue(rework_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return qa_service.continue_rework(c.s, c.p, c.storage, rework_id)


@router.post("/reworks/{rework_id}/decision")
def rework_decision(rework_id: str, body: EscalationBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return qa_service.decide_escalation(c.s, c.p, c.storage, rework_id, decision=body.decision, reason=body.reason)


@router.get("/campaigns/{campaign_id}/reworks")
def reworks_list(campaign_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return qa_service.list_reworks(c.s, c.p, campaign_id)


@router.post("/qa-runs/{qa_run_id}/select", status_code=201)
def qa_select(qa_run_id: str, body: SelectBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return delivery_service.select_clip(c.s, c.p, qa_run_id, mode=body.mode, reason=body.reason)


@router.get("/campaigns/{campaign_id}/quality-lab")
def quality_lab(campaign_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return qa_service.quality_lab(c.s, c.p, campaign_id)


@router.post("/campaigns/{campaign_id}/edl", status_code=201)
def edl_build(campaign_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return delivery_service.build_edl(c.s, c.p, campaign_id)


@router.get("/campaigns/{campaign_id}/edl")
def edl_latest(campaign_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return delivery_service.latest_edl(c.s, c.p, campaign_id)


@router.post("/edls/{edl_id}/render", status_code=201)
def edl_render(edl_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return delivery_service.render(c.s, c.p, c.storage, edl_id)


@router.get("/campaigns/{campaign_id}/deliveries")
def deliveries(campaign_id: str, c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return delivery_service.list_deliveries(c.s, c.p, campaign_id)


@router.post("/deliveries/{delivery_id}/g4", status_code=201)
def delivery_g4(delivery_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return delivery_service.request_g4(c.s, c.p, delivery_id)


@router.post("/deliveries/{delivery_id}/finalize")
def delivery_finalize(delivery_id: str, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return delivery_service.finalize(c.s, c.p, c.storage, delivery_id)


@router.get("/deliveries/{delivery_id}/download")
def delivery_download(delivery_id: str, c: Ctx = Depends(ctx)) -> Response:
    return Response(content=delivery_service.download(c.s, c.p, c.storage, delivery_id), media_type="video/mp4",
                    headers={"Content-Disposition": f'attachment; filename="{delivery_id}.mp4"'})


@router.get("/ops/health")
def ops_health(s: Session = Depends(anon)) -> dict[str, Any]:
    return studio_ops.health(s)


@router.get("/ops/metrics")
def ops_metrics(c: Ctx = Depends(ctx)) -> dict[str, Any]:
    c.p.require("read")
    return studio_ops.metrics(c.s, c.p.workspace_id)


@router.get("/ops/metrics.prom")
def ops_metrics_prom(c: Ctx = Depends(ctx)) -> Response:
    c.p.require("read")
    return Response(content=studio_ops.prometheus(studio_ops.metrics(c.s, c.p.workspace_id)), media_type="text/plain; version=0.0.4")
