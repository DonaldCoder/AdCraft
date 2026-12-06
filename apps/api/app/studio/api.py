"""Studio HTTP API (/api/studio/v1). Resources are always filtered by the caller's Workspace."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.v2.persistence import require_v2_persistence
from app.core.config import Settings, get_settings
from app.persistence.database import create_v2_database
from app.studio import approvals, assets, campaigns, identity
from app.studio.core import Principal, authenticate, run_idempotent
from app.studio.errors import StudioError
from app.studio.storage import LocalObjectStorage, ObjectStorage

router = APIRouter(prefix="/api/studio/v1", tags=["studio"], dependencies=[Depends(require_v2_persistence)])


@dataclass
class Ctx:
    s: Session
    p: Principal
    storage: ObjectStorage
    idem: str | None


def _storage(settings: Settings) -> ObjectStorage:
    return LocalObjectStorage(settings.media_data_dir / "studio")


def _secret(settings: Settings) -> str:
    import os
    return os.getenv("STUDIO_UPLOAD_SECRET") or ("studio-local-" + str(settings.media_data_dir.resolve()))


def _session(settings: Settings) -> Iterator[Session]:
    database = create_v2_database(settings.media_data_dir)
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


@router.post("/members", status_code=201)
def add_member(body: MemberBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return identity.add_member(c.s, c.p, email=body.email, display_name=body.display_name, role=body.role, kind=body.kind)


@router.get("/members")
def members(c: Ctx = Depends(ctx)) -> list[dict[str, Any]]:
    return identity.list_members(c.s, c.p)


@router.get("/me")
def me(c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return {"user_id": c.p.user_id, "workspace_id": c.p.workspace_id, "role": c.p.role}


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


@router.post("/assets/{asset_id}/extra-angles", status_code=201)
def extra_angle(asset_id: str, body: ExtraAngleBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    """Open an EXTRA_ANGLE work order whose parent is the exact current version of the source asset."""

    source = assets.get_asset(c.s, c.p, asset_id)
    if not source["current_version_id"]:
        raise StudioError("ASSET_HAS_NO_VERSION", "Source asset has no version.", 409)
    return assets.create_work_order(c.s, c.p, campaign_id=body.campaign_id, asset_type="EXTRA_ANGLE", operation="EXTRA_ANGLE",
                                    requirements={"name": body.angle_name, "parent_refs": [{"asset_id": asset_id, "version_id": source["current_version_id"]}],
                                                  "parent_asset_id": asset_id, "compat": body.compat or {}}, idempotency_key=c.idem)


@router.put("/assets/versions/{version_id}/rights")
def put_rights(version_id: str, body: RightsBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.set_rights(c.s, c.p, version_id, **body.model_dump())


@router.post("/assets/versions/{version_id}/release-lock")
def release_lock(version_id: str, reason: str = Query(min_length=1), c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return approvals.release_lock(c.s, c.p, version_id, reason)


# ------------------------------------------------------------------ work orders
@router.post("/assets/work-orders", status_code=201)
def create_work_order(body: WorkOrderBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return assets.create_work_order(c.s, c.p, campaign_id=body.campaign_id, asset_type=body.asset_type, operation=body.operation,
                                    asset_id=body.asset_id, requirements=body.requirements, idempotency_key=c.idem)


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
def approval_decide(approval_id: str, body: DecisionBody, c: Ctx = Depends(ctx)) -> dict[str, Any]:
    return approvals.decide(c.s, c.p, approval_id, decision=body.decision, artifact_version_id=body.artifact_version_id,
                            content_hash=body.content_hash, comment=body.comment)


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
