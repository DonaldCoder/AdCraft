"""Campaigns, briefs, canvas link, Bibles, BrandProfile and the dashboard."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.core import Principal, audit, get_scoped, outbox
from app.studio.errors import StudioError
from app.studio.models import (
    StudioApprovalRequest,
    StudioAsset,
    StudioAssetVersion,
    StudioBible,
    StudioBrandProfile,
    StudioCampaign,
    StudioOutbox,
    StudioWorkOrder,
)

BRIEF_REQUIRED = ("product", "objective")
BIBLE_REQUIRED: dict[str, tuple[str, ...]] = {
    "CHARACTER": ("name", "identity_traits"),
    "BACKGROUND": ("name", "location", "lighting"),
    "PRODUCT_VISUAL": ("sku", "packaging_states"),
    "WARDROBE": ("name", "items"),
    "AUDIENCE": ("segments",),
    "STYLE": ("palette", "tone"),
}
BRAND_REQUIRED = ("name", "palette", "fonts", "tone", "disclaimers", "default_style")


def campaign_dict(row: StudioCampaign) -> dict[str, Any]:
    return {"id": row.id, "name": row.name, "status": row.status, "brief": json.loads(row.brief_json), "brief_hash": row.brief_hash,
            "canvas_workflow_id": row.canvas_workflow_id, "brand_profile_version_id": row.brand_profile_version_id,
            "budget_limit_fen": row.budget_limit_fen, "currency": row.currency, "created_by": row.created_by, "created_at": row.created_at}


def create_campaign(s: Session, p: Principal, *, name: str, brief: dict[str, Any], budget_limit_fen: int | None = None,
                    canvas_workflow_id: str | None = None) -> dict[str, Any]:
    p.require("write")
    missing = [k for k in BRIEF_REQUIRED if not brief.get(k)]
    if missing:
        raise StudioError("BRIEF_INCOMPLETE", f"Brief missing: {missing}", 422, missing=missing)
    if budget_limit_fen is not None and budget_limit_fen != d.DEFAULT_CAMPAIGN_BUDGET_FEN:
        p.require("admin")  # only an owner may move the CNY 160 default
    limit = d.DEFAULT_CAMPAIGN_BUDGET_FEN if budget_limit_fen is None else budget_limit_fen
    if limit < 0:
        raise StudioError("INVALID_BUDGET", "Budget must be >= 0.", 422)
    brand = s.scalar(select(StudioBrandProfile).where(StudioBrandProfile.workspace_id == p.workspace_id).order_by(StudioBrandProfile.version_no.desc()).limit(1))
    now = d.now_iso()
    row = StudioCampaign(id=d.new_id(), workspace_id=p.workspace_id, name=name, status="DRAFT", brief_json=d.canonical_json(brief),
                         brief_hash=d.hash_json(brief), budget_limit_fen=limit, currency="CNY", created_by=p.user_id,
                         brand_profile_version_id=brand.id if brand else None, created_at=now, updated_at=now)
    s.add(row)
    s.flush()
    if canvas_workflow_id:
        link_canvas(s, p, row.id, canvas_workflow_id)
    audit(s, p, "campaign.create", "campaign", row.id, {"budget_fen": limit})
    outbox(s, p, "campaign", row.id, "campaign.created", {"name": name})
    return campaign_dict(row)


def link_canvas(s: Session, p: Principal, campaign_id: str, workflow_id: str) -> dict[str, Any]:
    """Associate the Campaign with an existing AdCraft canvas workflow (the canvas is a view, not the fact source)."""

    p.require("write")
    row = get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    found = s.execute(text("SELECT 1 FROM agent_canvas_workflows WHERE workflow_id = :w"), {"w": workflow_id}).first()
    if found is None:
        raise StudioError("CANVAS_NOT_FOUND", "No AdCraft canvas workflow with that id.", 404)
    taken = s.scalar(select(StudioCampaign.id).where(StudioCampaign.canvas_workflow_id == workflow_id, StudioCampaign.id != row.id))
    if taken:
        raise StudioError("CANVAS_ALREADY_LINKED", "Canvas is linked to another campaign.", 409)
    row.canvas_workflow_id, row.updated_at = workflow_id, d.now_iso()
    audit(s, p, "campaign.link_canvas", "campaign", row.id, {"workflow_id": workflow_id})
    return campaign_dict(row)


def update_brief(s: Session, p: Principal, campaign_id: str, brief: dict[str, Any]) -> dict[str, Any]:
    p.require("write")
    row = get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    if row.status not in ("DRAFT",):
        raise StudioError("BRIEF_FROZEN", "Brief can only change while the campaign is a draft.", 409)
    missing = [k for k in BRIEF_REQUIRED if not brief.get(k)]
    if missing:
        raise StudioError("BRIEF_INCOMPLETE", f"Brief missing: {missing}", 422, missing=missing)
    row.brief_json, row.brief_hash, row.updated_at = d.canonical_json(brief), d.hash_json(brief), d.now_iso()
    audit(s, p, "campaign.brief", "campaign", row.id, {"hash": row.brief_hash})
    return campaign_dict(row)


def list_campaigns(s: Session, p: Principal) -> list[dict[str, Any]]:
    p.require("read")
    return [campaign_dict(r) for r in s.scalars(select(StudioCampaign).where(StudioCampaign.workspace_id == p.workspace_id).order_by(StudioCampaign.created_at))]


def get_campaign(s: Session, p: Principal, campaign_id: str) -> dict[str, Any]:
    p.require("read")
    return campaign_dict(get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND"))


def dashboard(s: Session, p: Principal) -> dict[str, Any]:
    p.require("read")
    ws = p.workspace_id

    def count(model: Any, *where: Any) -> int:
        return s.scalar(select(func.count()).select_from(model).where(model.workspace_id == ws, *where)) or 0

    by_type = dict(s.execute(select(StudioAsset.asset_type, func.count()).where(StudioAsset.workspace_id == ws).group_by(StudioAsset.asset_type)).all())
    by_status = dict(s.execute(select(StudioAssetVersion.status, func.count()).where(StudioAssetVersion.workspace_id == ws).group_by(StudioAssetVersion.status)).all())
    pending = dict(s.execute(select(StudioApprovalRequest.gate_code, func.count()).where(
        StudioApprovalRequest.workspace_id == ws, StudioApprovalRequest.status == "PENDING").group_by(StudioApprovalRequest.gate_code)).all())
    return {
        "campaigns": count(StudioCampaign), "assets_by_type": by_type, "versions_by_status": by_status,
        "pending_approvals_by_gate": pending, "open_work_orders": count(StudioWorkOrder, StudioWorkOrder.status.notin_(("APPROVED", "LOCKED", "REFERENCED_BY_SHOT", "SUPERSEDED", "CANCELLED"))),
        "unpublished_outbox": s.scalar(select(func.count()).select_from(StudioOutbox).where(StudioOutbox.workspace_id == ws, StudioOutbox.published_at.is_(None))) or 0,
    }


# --------------------------------------------------------------------------- bibles
def bible_dict(row: StudioBible) -> dict[str, Any]:
    return {"id": row.id, "bible_type": row.bible_type, "key": row.key, "version_no": row.version_no, "campaign_id": row.campaign_id,
            "content": json.loads(row.content_json), "content_hash": row.content_hash, "status": row.status, "created_by": row.created_by}


def create_bible_version(s: Session, p: Principal, *, bible_type: str, key: str, content: dict[str, Any], campaign_id: str | None = None) -> dict[str, Any]:
    p.require("write")
    if bible_type not in d.BIBLE_TYPES:
        raise StudioError("INVALID_BIBLE_TYPE", f"bible_type must be one of {d.BIBLE_TYPES}.", 422)
    missing = [k for k in BIBLE_REQUIRED[bible_type] if k not in content]
    if missing:
        raise StudioError("BIBLE_INCOMPLETE", f"{bible_type} bible missing {missing}", 422, missing=missing)
    if campaign_id:
        get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    latest = s.scalar(select(StudioBible).where(StudioBible.workspace_id == p.workspace_id, StudioBible.bible_type == bible_type,
                                                StudioBible.key == key, StudioBible.campaign_id.is_(campaign_id) if campaign_id is None else StudioBible.campaign_id == campaign_id)
                      .order_by(StudioBible.version_no.desc()).limit(1))
    content_hash = d.hash_json(content)
    if latest is not None and latest.content_hash == content_hash:
        return bible_dict(latest)
    now = d.now_iso()
    row = StudioBible(id=d.new_id(), workspace_id=p.workspace_id, campaign_id=campaign_id, bible_type=bible_type, key=key,
                      version_no=(latest.version_no + 1) if latest else 1, content_json=d.canonical_json(content),
                      content_hash=content_hash, status="DRAFT", created_by=p.user_id, created_at=now, updated_at=now)
    s.add(row)
    s.flush()
    audit(s, p, "bible.version", "bible", row.id, {"type": bible_type, "key": key, "version": row.version_no})
    outbox(s, p, "bible", row.id, "bible.versioned", {"type": bible_type, "version": row.version_no})
    return bible_dict(row)


def list_bibles(s: Session, p: Principal, bible_type: str | None = None, campaign_id: str | None = None) -> list[dict[str, Any]]:
    p.require("read")
    query = select(StudioBible).where(StudioBible.workspace_id == p.workspace_id).order_by(StudioBible.bible_type, StudioBible.key, StudioBible.version_no)
    if bible_type:
        query = query.where(StudioBible.bible_type == bible_type)
    if campaign_id:
        query = query.where(StudioBible.campaign_id == campaign_id)
    return [bible_dict(r) for r in s.scalars(query)]


def get_bible(s: Session, p: Principal, bible_id: str) -> dict[str, Any]:
    p.require("read")
    return bible_dict(get_scoped(s, StudioBible, p, bible_id, "BIBLE_NOT_FOUND"))


# --------------------------------------------------------------------------- brand
def put_brand_profile(s: Session, p: Principal, content: dict[str, Any]) -> dict[str, Any]:
    p.require("admin")
    missing = [k for k in BRAND_REQUIRED if k not in content]
    if missing:
        raise StudioError("BRAND_INCOMPLETE", f"BrandProfile missing {missing}", 422, missing=missing)
    latest = s.scalar(select(StudioBrandProfile).where(StudioBrandProfile.workspace_id == p.workspace_id).order_by(StudioBrandProfile.version_no.desc()).limit(1))
    content_hash = d.hash_json(content)
    if latest is not None and latest.content_hash == content_hash:
        return brand_dict(latest)
    now = d.now_iso()
    row = StudioBrandProfile(id=d.new_id(), workspace_id=p.workspace_id, version_no=(latest.version_no + 1) if latest else 1,
                             content_json=d.canonical_json(content), content_hash=content_hash, created_by=p.user_id, created_at=now, updated_at=now)
    s.add(row)
    s.flush()
    audit(s, p, "brand.version", "brand_profile", row.id, {"version": row.version_no})
    return brand_dict(row)


def brand_dict(row: StudioBrandProfile) -> dict[str, Any]:
    return {"id": row.id, "version_no": row.version_no, "content": json.loads(row.content_json), "content_hash": row.content_hash}


def get_brand_profile(s: Session, p: Principal) -> dict[str, Any] | None:
    p.require("read")
    row = s.scalar(select(StudioBrandProfile).where(StudioBrandProfile.workspace_id == p.workspace_id).order_by(StudioBrandProfile.version_no.desc()).limit(1))
    return None if row is None else brand_dict(row)
