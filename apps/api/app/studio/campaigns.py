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


# --------------------------------------------------------------------------- pilot report & effort
def record_pilot_effort(
    s: Session, p: Principal, campaign_id: str, *, role: str, stage: str, minutes: int, note: str = ""
) -> dict[str, Any]:
    p.require("write")
    get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    if minutes <= 0:
        raise StudioError("INVALID_MINUTES", "minutes must be > 0.", 422)
    payload = {"role": role.strip(), "stage": stage.strip(), "minutes": int(minutes), "note": note.strip()}
    audit(s, p, "pilot.effort", "campaign", campaign_id, payload)
    s.flush()
    return {"campaign_id": campaign_id, **payload, "actor_id": p.user_id, "recorded_at": d.now_iso()}


def record_pilot_evaluation(
    s: Session, p: Principal, campaign_id: str, *, verdict: str, score: int, note: str = ""
) -> dict[str, Any]:
    p.require("write")
    get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    if verdict not in ("USABLE", "NEEDS_REVISION", "NOT_USABLE"):
        raise StudioError("INVALID_VERDICT", "verdict must be USABLE, NEEDS_REVISION, or NOT_USABLE.", 422)
    if not (1 <= int(score) <= 5):
        raise StudioError("INVALID_SCORE", "score must be between 1 and 5.", 422)
    payload = {"verdict": verdict, "score": int(score), "note": note.strip()}
    audit(s, p, "pilot.evaluation", "campaign", campaign_id, payload)
    s.flush()
    return {"campaign_id": campaign_id, **payload, "actor_id": p.user_id, "recorded_at": d.now_iso()}


def pilot_report(s: Session, p: Principal, campaign_id: str) -> dict[str, Any]:
    """Compute live Phase 1 Pilot acceptance & cost report (PRD §7.4 & §9) from persisted campaign records."""
    from app.studio.generation.service import campaign_budget
    from app.studio.models import (
        StudioAuditLog,
        StudioCompiledPrompt,
        StudioDelivery,
        StudioGenerationJob,
        StudioQaRun,
        StudioRework,
        StudioShot,
        StudioShotPackage,
        StudioShotSelection,
    )

    p.require("read")
    camp = get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    budget = campaign_budget(s, p, campaign_id)

    shots = list(s.scalars(select(StudioShot).where(StudioShot.campaign_id == campaign_id).order_by(StudioShot.sequence)))
    jobs = list(s.scalars(select(StudioGenerationJob).where(StudioGenerationJob.campaign_id == campaign_id)))
    qa_runs = list(s.scalars(select(StudioQaRun).where(StudioQaRun.campaign_id == campaign_id)))
    reworks = list(s.scalars(select(StudioRework).where(StudioRework.campaign_id == campaign_id)))
    selections = list(s.scalars(select(StudioShotSelection).where(StudioShotSelection.campaign_id == campaign_id).order_by(StudioShotSelection.created_at.asc())))
    deliveries = list(s.scalars(select(StudioDelivery).where(StudioDelivery.campaign_id == campaign_id).order_by(StudioDelivery.created_at.desc())))
    approvals_rows = list(s.scalars(select(StudioApprovalRequest).where(StudioApprovalRequest.campaign_id == campaign_id)))
    work_orders = list(s.scalars(select(StudioWorkOrder).where(StudioWorkOrder.campaign_id == campaign_id)))

    latest_sel: dict[str, StudioShotSelection] = {sel.shot_id: sel for sel in selections}
    shot_items: list[dict[str, Any]] = []
    sh006_status = "MISSING"
    for sh in shots:
        pkg = s.scalar(select(StudioShotPackage).where(StudioShotPackage.shot_id == sh.id).order_by(StudioShotPackage.version_no.desc()).limit(1))
        comp = s.scalar(select(StudioCompiledPrompt).where(StudioCompiledPrompt.shot_package_id == pkg.id).order_by(StudioCompiledPrompt.created_at.desc()).limit(1)) if pkg else None
        sh_jobs = [j for j in jobs if j.shot_id == sh.id]
        sh_qa = [q for q in qa_runs if q.shot_id == sh.id]
        sh_rw = [w for w in reworks if w.shot_id == sh.id]
        sel = latest_sel.get(sh.id)
        if sh.shot_code == "SH-006":
            if sel and sel.mode == "PASS":
                sh006_status = "PASSED"
            elif sel:
                sh006_status = "WAIVER"
            elif any(q.verdict == "FAILED" for q in sh_qa):
                sh006_status = "FAILED"
            else:
                sh006_status = "PENDING"
        shot_items.append({
            "shot_id": sh.id, "shot_code": sh.shot_code, "duration_ms": sh.duration_ms, "aspect": sh.aspect,
            "has_package": pkg is not None, "compile_status": comp.status if comp else None,
            "job_count": len(sh_jobs), "qa_count": len(sh_qa), "rework_count": len(sh_rw),
            "selected_mode": sel.mode if sel else None,
        })

    selected_count = sum(1 for item in shot_items if item["selected_mode"] is not None)
    final_deliveries = [x for x in deliveries if x.status == "FINAL"]
    label_gate_ok = False
    for dlv in deliveries:
        gate = json.loads(dlv.label_gate_json or "[]")
        if gate and all(g.get("status") == "PASS" for g in gate):
            label_gate_ok = True
            break

    gate_summary: dict[str, dict[str, int]] = {}
    for g in ("G1", "G2", "G3", "G4"):
        g_rows = [a for a in approvals_rows if a.gate_code == g]
        gate_summary[g] = {
            "total": len(g_rows),
            "approved": sum(1 for a in g_rows if a.status == "APPROVED"),
            "pending": sum(1 for a in g_rows if a.status == "PENDING"),
            "rejected": sum(1 for a in g_rows if a.status == "REJECTED"),
        }

    reused_wo = sum(1 for wo in work_orders if wo.reuse_result in ("REUSE_FULL", "REUSE_PARTIAL"))
    reuse_rate = round(reused_wo / len(work_orders), 2) if work_orders else 0.0

    audit_rows = list(s.scalars(
        select(StudioAuditLog)
        .where(
            StudioAuditLog.workspace_id == p.workspace_id,
            StudioAuditLog.subject_type == "campaign",
            StudioAuditLog.subject_id == campaign_id,
            StudioAuditLog.action.in_(("pilot.effort", "pilot.evaluation")),
        )
        .order_by(StudioAuditLog.id.asc())
    ))
    effort_logs: list[dict[str, Any]] = []
    evaluation: dict[str, Any] | None = None
    for row in audit_rows:
        detail = json.loads(row.detail_json or "{}")
        if row.action == "pilot.effort":
            effort_logs.append({"id": row.id, "actor_id": row.actor_id, "occurred_at": row.occurred_at, **detail})
        elif row.action == "pilot.evaluation":
            evaluation = {"id": row.id, "actor_id": row.actor_id, "occurred_at": row.occurred_at, **detail}

    total_effort_minutes = sum(int(e.get("minutes", 0)) for e in effort_logs)
    within_budget = (budget["settled_fen"] + budget["reserved_fen"]) <= budget["limit_fen"]
    traceable = bool(camp.brief_hash) and (len(shots) > 0 or len(work_orders) > 0)

    checklist = [
        {
            "id": "e2e_flow", "title": "1. 从 Brief 到最终导出完整跑通一轮流程",
            "target": "存在 FINAL 定稿交付",
            "status": "PASS" if final_deliveries else ("WARN" if deliveries else "PENDING"),
            "detail": f"定稿交付 {len(final_deliveries)} 个 / 总交付 {len(deliveries)} 个",
        },
        {
            "id": "usable_shots", "title": "2. 6 个镜头中至少 4 个达到业务可用标准",
            "target": "已选用 ≥ 4/6 镜头",
            "status": "PASS" if selected_count >= 4 else ("WARN" if selected_count > 0 else "PENDING"),
            "detail": f"当前已选用 {selected_count} / {len(shots) or 6} 镜头",
        },
        {
            "id": "sh006_face", "title": "3. SH-006 正脸镜头达到预先约定的可用标准",
            "target": "SH-006 通过 QA 并选用",
            "status": "PASS" if sh006_status == "PASSED" else ("WARN" if sh006_status == "WAIVER" else ("FAIL" if sh006_status == "FAILED" else "PENDING")),
            "detail": f"SH-006 状态：{sh006_status}",
        },
        {
            "id": "packaging_l0", "title": "4. 产品包装与 L0 关键标签通过人工与门禁检查",
            "target": "交付标签质量门全部 PASS",
            "status": "PASS" if label_gate_ok else "PENDING",
            "detail": "标签门禁已全部通过" if label_gate_ok else "待完成渲染与标签质量门检查",
        },
        {
            "id": "budget_cap", "title": "5. 单次试点生成成本不超过 ¥160 且所有调用有记录",
            "target": f"总消耗 ≤ ¥{budget['limit_fen'] / 100:.2f}",
            "status": "PASS" if within_budget else "FAIL",
            "detail": f"已结算 ¥{budget['settled_fen'] / 100:.2f}，已预留 ¥{budget['reserved_fen'] / 100:.2f}，任务 {len(jobs)} 个",
        },
        {
            "id": "single_shot_rework", "title": "6. 至少演示一次单镜头局部返工（不重生成整片）",
            "target": "单镜返工记录 ≥ 1",
            "status": "PASS" if len(reworks) >= 1 else "PENDING",
            "detail": f"已记录单镜返工 {len(reworks)} 次",
        },
        {
            "id": "traceability", "title": "7. Campaign、素材版本、Prompt、QA 与审批全链路可追溯",
            "target": "Brief 哈希、资产/镜头、审批记录齐全",
            "status": "PASS" if traceable and len(approvals_rows) > 0 else ("WARN" if traceable else "PENDING"),
            "detail": f"Brief Hash {camp.brief_hash[:12]} · 审批记录 {len(approvals_rows)} 条 · QA {len(qa_runs)} 轮",
        },
        {
            "id": "business_value", "title": "8. 运营/品牌人员评估是否具备真实业务使用价值",
            "target": "完成业务可用性评估登记",
            "status": "PASS" if evaluation and evaluation.get("verdict") == "USABLE" else ("WARN" if evaluation else "PENDING"),
            "detail": f"结论：{evaluation['verdict']}（{evaluation['score']}/5）" if evaluation else "待运营/品牌方填写评估",
        },
    ]

    return {
        "campaign": campaign_dict(camp),
        "budget": {**budget, "within_cap": within_budget},
        "shots": {"total": len(shots), "target_count": 6, "selected_count": selected_count, "usable_target": 4, "sh006_status": sh006_status, "items": shot_items},
        "rework": {"total_reworks": len(reworks), "demonstrated": len(reworks) >= 1},
        "assets": {"work_order_count": len(work_orders), "reused_count": reused_wo, "reuse_rate": reuse_rate},
        "approvals": gate_summary,
        "deliveries": {"count": len(deliveries), "final_count": len(final_deliveries), "label_gate_passed": label_gate_ok},
        "effort_logs": effort_logs,
        "total_effort_minutes": total_effort_minutes,
        "evaluation": evaluation,
        "checklist": checklist,
    }
