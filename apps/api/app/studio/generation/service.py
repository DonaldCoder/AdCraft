"""Generation domain: capability registry, job creation, budget reservation / settlement, state transitions.

Rules enforced here: nothing is submitted without an approved prompt (G3 for shots, prompt review for panels), a budget
reservation is made in the same transaction as the job, a submission intent is committed before any provider call,
an uncertain submit is never retried blindly, and money only moves through append-only ledger rows."""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.studio import approvals
from app.studio import domain as d
from app.studio.core import Principal, audit, get_scoped, outbox
from app.studio.db import lock_row
from app.studio.errors import StudioError
from app.studio.generation import adapters as ad
from app.studio.models import (
    StudioApprovalRequest,
    StudioAssetVersion,
    StudioBudgetReservation,
    StudioCampaign,
    StudioCapability,
    StudioCompiledPrompt,
    StudioCostLedger,
    StudioGenerationJob,
    StudioGenerationRecord,
    StudioPromptArtifact,
    StudioProviderAttempt,
    StudioProviderEvent,
    StudioProviderTask,
    StudioReferenceBundle,
    StudioRights,
    StudioShot,
    StudioShotPackage,
    StudioSubmissionIntent,
    StudioWorkOrder,
    StudioWorkOrderPanel,
)

POLL_INTERVAL_S = 5
MAX_COLLECT_FAILURES = 5
MAX_NOT_SENT = 5
LEASE_S = 120
MIN_NOT_FOUND_LOOKUPS = 2
MAX_OUTPUT_BYTES = {"VIDEO": 500 * 1024 * 1024, "IMAGE": d.MAX_UPLOAD_BYTES}
ACTIVE = ("CREATED", "VALIDATED", "BUDGET_RESERVED", "SUBMITTING", "SUBMITTED", "RUNNING", "COLLECTING", "SUBMIT_UNKNOWN", "RECONCILING",
          "MANUAL_RECONCILIATION", "CANCEL_REQUESTED")
TERMINAL = ("SUCCEEDED", "FAILED", "CANCELLED", "RESULT_INVALID")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.isoformat(timespec="microseconds")


def _j(text: str | None) -> Any:
    return json.loads(text) if text else None


def reconcile_grace_s(environ: Mapping[str, str] | None = None) -> int:
    return int((environ or os.environ).get("STUDIO_RECONCILE_GRACE_S", "120"))


# --------------------------------------------------------------------------- capability registry
DEFAULT_CAPABILITIES = (
    {"code": "video.i2v", "kind": "VIDEO", "provider_id": "video-http", "model_env": "STUDIO_VIDEO_MODEL", "unit": "PER_SECOND",
     "price_env": "STUDIO_VIDEO_FEN_PER_SECOND", "limits": {"min_duration_ms": 1000, "max_duration_ms": 10000, "aspects": ["9:16", "16:9", "1:1"], "max_references": 4}},
    {"code": "image.panel", "kind": "IMAGE", "provider_id": "image-http", "model_env": "STUDIO_IMAGE_MODEL", "unit": "PER_IMAGE",
     "price_env": "STUDIO_IMAGE_FEN_PER_IMAGE", "limits": {"aspects": ["9:16", "16:9", "1:1", "3:4", "4:3"], "max_references": 4}},
)


def capability_dict(row: StudioCapability) -> dict[str, Any]:
    return {"id": row.id, "code": row.code, "kind": row.kind, "provider_id": row.provider_id, "model_id": row.model_id,
            "model_version": row.model_version, "enabled": bool(row.enabled), "limits": _j(row.limits_json), "price_unit": row.price_unit,
            "price_fen": row.price_fen, "supports_webhook": bool(row.supports_webhook),
            "supports_request_key_lookup": bool(row.supports_request_key_lookup)}


def ensure_capabilities(s: Session, workspace_id: str, environ: Mapping[str, str] | None = None) -> None:
    env = environ or os.environ
    have = set(s.scalars(select(StudioCapability.code).where(StudioCapability.workspace_id == workspace_id)))
    now = d.now_iso()
    for item in DEFAULT_CAPABILITIES:
        if item["code"] in have:
            continue
        price = env.get(item["price_env"])
        s.add(StudioCapability(
            id=d.new_id(), workspace_id=workspace_id, code=item["code"], kind=item["kind"], provider_id=item["provider_id"],
            model_id=env.get(item["model_env"], "unconfigured"), model_version=env.get(item["model_env"] + "_VERSION", ""),
            limits_json=d.canonical_json(item["limits"]), price_unit=item["unit"], price_fen=int(price) if price else None,
            supports_webhook=0, supports_request_key_lookup=0, created_at=now, updated_at=now))
    s.flush()


def list_capabilities(s: Session, p: Principal) -> list[dict[str, Any]]:
    p.require("read")
    ensure_capabilities(s, p.workspace_id)
    return [capability_dict(r) for r in s.scalars(select(StudioCapability).where(StudioCapability.workspace_id == p.workspace_id).order_by(StudioCapability.code))]


def update_capability(s: Session, p: Principal, code: str, changes: dict[str, Any]) -> dict[str, Any]:
    p.require("admin")
    ensure_capabilities(s, p.workspace_id)
    row = s.scalar(select(StudioCapability).where(StudioCapability.workspace_id == p.workspace_id, StudioCapability.code == code))
    if row is None:
        raise StudioError("CAPABILITY_NOT_FOUND", "Not found.", 404)
    if "price_fen" in changes and changes["price_fen"] is not None and changes["price_fen"] <= 0:
        raise StudioError("INVALID_PRICE", "price_fen must be positive.", 422)
    for key in ("model_id", "model_version", "price_fen", "provider_id", "supports_webhook", "supports_request_key_lookup"):
        if key in changes and changes[key] is not None:
            setattr(row, key, int(changes[key]) if key.startswith("supports") else changes[key])
    if "enabled" in changes and changes["enabled"] is not None:
        row.enabled = int(bool(changes["enabled"]))
    if changes.get("limits") is not None:
        row.limits_json = d.canonical_json(changes["limits"])
    row.updated_at = d.now_iso()
    audit(s, p, "capability.update", "capability", row.id, {"code": code, "fields": sorted(changes)})
    return capability_dict(row)


def _capability(s: Session, p: Principal, code: str, kind: str) -> StudioCapability:
    ensure_capabilities(s, p.workspace_id)
    row = s.scalar(select(StudioCapability).where(StudioCapability.workspace_id == p.workspace_id, StudioCapability.code == code))
    if row is None or row.kind != kind:
        raise StudioError("CAPABILITY_NOT_FOUND", f"No {kind} capability '{code}'.", 404)
    if not row.enabled:
        raise StudioError("CAPABILITY_DISABLED", "Capability is disabled.", 409)
    if row.model_id == "unconfigured":
        raise StudioError("MODEL_NOT_CONFIGURED", "Set a model for this capability before generating.", 409, capability=code)
    if row.price_fen is None:
        raise StudioError("PRICE_NOT_CONFIGURED", "A price is required so the cost can be reserved before submitting.", 409, capability=code)
    return row


def _require_provider(row: StudioCapability, environ: Mapping[str, str] | None) -> None:
    adapter = ad.get_adapter(row.provider_id, environ)
    missing = adapter.missing_config()
    if missing:
        raise StudioError("PROVIDER_NOT_CONFIGURED", f"Provider {row.provider_id} is not configured.", 409, missing=missing)


# --------------------------------------------------------------------------- budget
def budget_summary(s: Session, campaign_id: str) -> dict[str, Any]:
    campaign = s.get(StudioCampaign, campaign_id)
    settled = s.scalar(select(func.coalesce(func.sum(StudioCostLedger.amount_fen), 0)).where(StudioCostLedger.campaign_id == campaign_id)) or 0
    reserved = s.scalar(select(func.coalesce(func.sum(StudioBudgetReservation.amount_fen), 0)).where(
        StudioBudgetReservation.campaign_id == campaign_id, StudioBudgetReservation.status == "RESERVED")) or 0
    return {"campaign_id": campaign_id, "currency": campaign.currency, "limit_fen": campaign.budget_limit_fen, "settled_fen": int(settled),
            "reserved_fen": int(reserved), "remaining_fen": campaign.budget_limit_fen - int(settled) - int(reserved)}


def campaign_budget(s: Session, p: Principal, campaign_id: str) -> dict[str, Any]:
    p.require("read")
    get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    return {**budget_summary(s, campaign_id), "ledger": [
        {"job_id": r.job_id, "entry_type": r.entry_type, "amount_fen": r.amount_fen, "provider_id": r.provider_id, "model_id": r.model_id,
         "external_reference": r.external_reference, "note": r.note, "created_at": r.created_at}
        for r in s.scalars(select(StudioCostLedger).where(StudioCostLedger.campaign_id == campaign_id).order_by(StudioCostLedger.created_at, StudioCostLedger.id))]}


def _lock_campaign(s: Session, campaign_id: str) -> StudioCampaign:
    """Serialise budget decisions per campaign: row lock on PostgreSQL, write lock (first statement is a write) on SQLite."""

    dialect = s.get_bind().dialect.name
    if dialect != "postgresql":
        s.execute(update(StudioCampaign).where(StudioCampaign.id == campaign_id).values(updated_at=StudioCampaign.updated_at))
    return s.execute(lock_row(select(StudioCampaign).where(StudioCampaign.id == campaign_id), dialect)).scalar_one()


def _reserve(s: Session, job: StudioGenerationJob) -> None:
    campaign = _lock_campaign(s, job.campaign_id)
    summary = budget_summary(s, campaign.id)
    if job.estimated_fen > summary["remaining_fen"]:
        raise StudioError("BUDGET_EXCEEDED", "The estimated cost exceeds the remaining campaign budget.", 409,
                          estimated_fen=job.estimated_fen, remaining_fen=summary["remaining_fen"], limit_fen=summary["limit_fen"])
    now = d.now_iso()
    s.add(StudioBudgetReservation(id=d.new_id(), workspace_id=job.workspace_id, campaign_id=job.campaign_id, job_id=job.id,
                                  amount_fen=job.estimated_fen, status="RESERVED", created_at=now, updated_at=now))


def _release(s: Session, job: StudioGenerationJob) -> None:
    resv = s.scalar(select(StudioBudgetReservation).where(StudioBudgetReservation.job_id == job.id))
    if resv is not None and resv.status == "RESERVED":
        resv.status, resv.updated_at = "RELEASED", d.now_iso()


def settle(s: Session, job: StudioGenerationJob, *, actual_fen: int, basis: str, reference: str, provider_id: str, model_id: str) -> None:
    """Move the reservation into the ledger exactly once. Over-spend is recorded, never hidden."""

    resv = s.scalar(select(StudioBudgetReservation).where(StudioBudgetReservation.job_id == job.id))
    if resv is None or resv.status != "RESERVED":
        return
    now = d.now_iso()
    if actual_fen > 0:
        s.add(StudioCostLedger(id=d.new_id(), workspace_id=job.workspace_id, campaign_id=job.campaign_id, job_id=job.id, entry_type="SETTLEMENT",
                               amount_fen=actual_fen, provider_id=provider_id, model_id=model_id, external_reference=f"settle:{reference}",
                               note=basis, created_by="generation-worker", created_at=now, updated_at=now))
    resv.status, resv.updated_at = "SETTLED", now
    if actual_fen > resv.amount_fen:
        audit(s, None, "budget.overrun", "generation_job", job.id, {"reserved": resv.amount_fen, "actual": actual_fen}, workspace_id=job.workspace_id)


def add_adjustment(s: Session, p: Principal, job_id: str, *, amount_fen: int, reference: str, note: str) -> dict[str, Any]:
    p.require("admin")
    job = get_scoped(s, StudioGenerationJob, p, job_id, "GENERATION_JOB_NOT_FOUND")
    if amount_fen == 0 or not reference.strip():
        raise StudioError("INVALID_ADJUSTMENT", "A non-zero amount and a reference are required.", 422)
    resv = s.scalar(select(StudioBudgetReservation).where(StudioBudgetReservation.job_id == job.id))
    if resv is None or resv.status == "RESERVED":
        raise StudioError("NOT_SETTLED", "Only settled jobs can be adjusted.", 409)
    _lock_campaign(s, job.campaign_id)
    if s.scalar(select(StudioCostLedger.id).where(StudioCostLedger.job_id == job.id, StudioCostLedger.external_reference == f"adj:{reference}")):
        raise StudioError("ADJUSTMENT_EXISTS", "This reference was already applied.", 409)
    cap = s.scalar(select(StudioCapability).where(StudioCapability.workspace_id == job.workspace_id, StudioCapability.code == job.capability_code))
    now = d.now_iso()
    s.add(StudioCostLedger(id=d.new_id(), workspace_id=job.workspace_id, campaign_id=job.campaign_id, job_id=job.id, entry_type="ADJUSTMENT",
                           amount_fen=amount_fen, provider_id=cap.provider_id, model_id=cap.model_id, external_reference=f"adj:{reference}",
                           note=note, created_by=p.user_id, created_at=now, updated_at=now))
    audit(s, p, "ledger.adjustment", "generation_job", job.id, {"amount_fen": amount_fen, "reference": reference})
    s.flush()
    return budget_summary(s, job.campaign_id)


# --------------------------------------------------------------------------- state helpers
def set_status(s: Session, job: StudioGenerationJob, status: str, **fields: Any) -> None:
    old = job.status
    job.status, job.updated_at = status, d.now_iso()
    for key, value in fields.items():
        setattr(job, key, value)
    audit(s, None, "generation.status", "generation_job", job.id, {"from": old, "to": status, **{k: v for k, v in fields.items() if k == "error_code"}},
          workspace_id=job.workspace_id)
    outbox(s, None, "generation_job", job.id, "generation.status", {"status": status}, workspace_id=job.workspace_id)


def job_dict(s: Session, job: StudioGenerationJob) -> dict[str, Any]:
    task = s.scalar(select(StudioProviderTask).where(StudioProviderTask.job_id == job.id))
    resv = s.scalar(select(StudioBudgetReservation).where(StudioBudgetReservation.job_id == job.id))
    record = s.scalar(select(StudioGenerationRecord).where(StudioGenerationRecord.job_id == job.id))
    intents = list(s.scalars(select(StudioSubmissionIntent).where(StudioSubmissionIntent.job_id == job.id).order_by(StudioSubmissionIntent.attempt_no)))
    attempts = list(s.scalars(select(StudioProviderAttempt).where(StudioProviderAttempt.job_id == job.id).order_by(StudioProviderAttempt.attempt_no)))
    return {
        "id": job.id, "campaign_id": job.campaign_id, "shot_id": job.shot_id, "work_order_id": job.work_order_id, "panel_code": job.panel_code,
        "capability_code": job.capability_code, "operation_type": job.operation_type, "status": job.status, "error_code": job.error_code,
        "prompt_artifact_id": job.prompt_artifact_id, "prompt_hash": job.prompt_hash, "params": _j(job.params_json), "params_hash": job.params_hash,
        "idempotency_key": job.idempotency_key, "client_request_key": job.client_request_key, "estimated_fen": job.estimated_fen, "attempt_count": job.attempt_count,
        "reservation": {"status": resv.status, "amount_fen": resv.amount_fen} if resv else None,
        "intents": [{"attempt_no": i.attempt_no, "status": i.status} for i in intents],
        "attempts": [{"attempt_no": a.attempt_no, "outcome": a.outcome, "provider_job_id": a.provider_job_id, "via": a.via, "error_code": a.error_code} for a in attempts],
        "task": ({"provider_job_id": task.provider_job_id, "status": task.status, "raw_status": task.raw_status, "cost_fen": task.cost_fen,
                  "poll_count": task.poll_count} if task else None),
        "record": ({"id": record.id, "status": record.status, "actual_fen": record.actual_fen, "cost_basis": record.cost_basis,
                    "output_hash": record.output_hash, "output_storage_key": record.output_storage_key, "output_info": _j(record.output_info_json)} if record else None),
        "created_at": job.created_at, "updated_at": job.updated_at,
    }


def get_job(s: Session, p: Principal, job_id: str) -> dict[str, Any]:
    p.require("read")
    return job_dict(s, get_scoped(s, StudioGenerationJob, p, job_id, "GENERATION_JOB_NOT_FOUND"))


def list_jobs(s: Session, p: Principal, campaign_id: str) -> list[dict[str, Any]]:
    p.require("read")
    get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    return [job_dict(s, j) for j in s.scalars(select(StudioGenerationJob).where(
        StudioGenerationJob.campaign_id == campaign_id, StudioGenerationJob.workspace_id == p.workspace_id).order_by(StudioGenerationJob.created_at, StudioGenerationJob.id))]


# --------------------------------------------------------------------------- job creation
def _estimate(cap: StudioCapability, params: dict[str, Any]) -> int:
    if cap.price_unit == "PER_SECOND":
        return math.ceil(params["duration_ms"] / 1000) * int(cap.price_fen or 0)
    return int(cap.price_fen or 0)


def _create_job(s: Session, p: Principal, *, cap: StudioCapability, campaign_id: str, shot_id: str | None, work_order_id: str | None,
                panel_code: str | None, prompt: StudioPromptArtifact, approval_request_id: str | None, params: dict[str, Any],
                references: list[dict[str, Any]], idempotency_key: str) -> tuple[dict[str, Any], bool]:
    existing = s.scalar(select(StudioGenerationJob).where(StudioGenerationJob.workspace_id == p.workspace_id, StudioGenerationJob.idempotency_key == idempotency_key))
    if existing is not None:
        return job_dict(s, existing), False
    _lock_campaign(s, campaign_id)  # before any insert that takes a KEY SHARE lock on the campaign, or concurrent creators deadlock
    existing = s.scalar(select(StudioGenerationJob).where(StudioGenerationJob.workspace_id == p.workspace_id, StudioGenerationJob.idempotency_key == idempotency_key))
    if existing is not None:
        return job_dict(s, existing), False
    limits = _j(cap.limits_json)
    if params.get("aspect") not in limits.get("aspects", [params.get("aspect")]):
        raise StudioError("ASPECT_UNSUPPORTED", "Capability does not support this aspect ratio.", 422)
    if "duration_ms" in params and not limits.get("min_duration_ms", 0) <= params["duration_ms"] <= limits.get("max_duration_ms", 10 ** 9):
        raise StudioError("DURATION_UNSUPPORTED", "Capability does not support this duration.", 422)
    if len(references) > limits.get("max_references", 99):
        raise StudioError("TOO_MANY_REFERENCES", "Too many references for this capability.", 422)
    now = d.now_iso()
    job = StudioGenerationJob(
        id=d.new_id(), workspace_id=p.workspace_id, campaign_id=campaign_id, shot_id=shot_id, work_order_id=work_order_id, panel_code=panel_code,
        capability_code=cap.code, operation_type="VIDEO_I2V" if cap.kind == "VIDEO" else "IMAGE_PANEL", status="CREATED",
        prompt_artifact_id=prompt.id, prompt_hash=prompt.prompt_hash, approval_request_id=approval_request_id, params_json=d.canonical_json(params),
        params_hash=d.hash_json(params), references_json=d.canonical_json(references), idempotency_key=idempotency_key,
        client_request_key="gen-" + d.hash_json({"k": idempotency_key})[7:39], estimated_fen=_estimate(cap, params), created_by=p.user_id,
        created_at=now, updated_at=now, next_action_at=now)
    if job.estimated_fen <= 0:
        raise StudioError("PRICE_NOT_CONFIGURED", "Estimated cost must be positive.", 409)
    try:
        with s.begin_nested():
            s.add(job)
            s.flush()
    except IntegrityError:
        existing = s.scalar(select(StudioGenerationJob).where(StudioGenerationJob.workspace_id == p.workspace_id, StudioGenerationJob.idempotency_key == idempotency_key))
        return job_dict(s, existing), False
    set_status(s, job, "VALIDATED")
    _reserve(s, job)
    set_status(s, job, "BUDGET_RESERVED")
    audit(s, p, "generation.create", "generation_job", job.id, {"capability": cap.code, "estimated_fen": job.estimated_fen})
    s.flush()
    return job_dict(s, job), True


def _rights_ok(s: Session, version_id: str) -> bool:
    row = s.scalars(select(StudioRights).where(StudioRights.asset_version_id == version_id).order_by(StudioRights.created_at.desc())).first()
    version = s.get(StudioAssetVersion, version_id)
    return bool(version and version.rights_status == "CLEARED" and (row is None or row.status == "CLEARED"))


def create_video_job(s: Session, p: Principal, shot_id: str, *, compiled_prompt_id: str, capability_code: str = "video.i2v",
                     environ: Mapping[str, str] | None = None, rework: dict[str, Any] | None = None) -> dict[str, Any]:
    p.require("write")
    shot = get_scoped(s, StudioShot, p, shot_id, "SHOT_NOT_FOUND")
    compiled = get_scoped(s, StudioCompiledPrompt, p, compiled_prompt_id, "COMPILED_PROMPT_NOT_FOUND")
    pkg = s.get(StudioShotPackage, compiled.shot_package_id)
    if pkg.shot_id != shot.id:
        raise StudioError("COMPILED_PROMPT_MISMATCH", "The compiled prompt belongs to another shot.", 409)
    if compiled.status != "COMPILED" or not compiled.prompt_artifact_id:
        raise StudioError("COMPILE_BLOCKED", "A blocked compilation cannot be generated.", 409)
    prompt = s.get(StudioPromptArtifact, compiled.prompt_artifact_id)
    g3 = s.scalars(select(StudioApprovalRequest).where(
        StudioApprovalRequest.workspace_id == p.workspace_id, StudioApprovalRequest.gate_code == "G3",
        StudioApprovalRequest.artifact_version_id == prompt.id, StudioApprovalRequest.status == "APPROVED")).first()
    if g3 is None or g3.content_hash != prompt.prompt_hash:
        raise StudioError("G3_NOT_APPROVED", "G3 must approve this exact prompt hash before generation.", 409)
    bundle = s.scalar(select(StudioReferenceBundle).where(StudioReferenceBundle.shot_package_id == pkg.id))
    if bundle is None or bundle.bundle_hash != compiled.bundle_hash:
        raise StudioError("BUNDLE_MISMATCH", "The reference bundle no longer matches the compiled prompt.", 409)
    refs = _j(bundle.refs_json)
    revoked = [r["asset_version_id"] for r in refs if not _rights_ok(s, r["asset_version_id"])]
    if revoked:
        raise StudioError("RIGHTS_NOT_CLEARED", "A referenced asset version is no longer rights-cleared.", 409, asset_version_ids=revoked)
    cap = _capability(s, p, capability_code, "VIDEO")
    _require_provider(cap, environ)
    params = {"duration_ms": shot.duration_ms, "aspect": shot.aspect, "model_id": cap.model_id, "model_version": cap.model_version, "candidate_count": 1}
    if rework:
        params["rework"] = rework
    pinned = [{"role": r["role"], "asset_version_id": r["asset_version_id"], "panel_code": r["panel_code"], "panel_hash": r.get("panel_hash") or r.get("content_hash")} for r in refs]
    key = f"generation:{shot.id}:{prompt.prompt_hash}:{cap.model_id}:{d.hash_json(params)}"
    result, created = _create_job(s, p, cap=cap, campaign_id=shot.campaign_id, shot_id=shot.id, work_order_id=None, panel_code=None, prompt=prompt,
                                  approval_request_id=g3.id, params=params, references=pinned, idempotency_key=key)
    return {**result, "created": created}


def create_panel_jobs(s: Session, p: Principal, work_order_id: str, *, prompt_artifact_id: str, aspect: str = "3:4", capability_code: str = "image.panel",
                      panels: list[str] | None = None, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Partial gap fill: one job per still-missing required panel; panels already reused/generated or in flight are skipped."""

    p.require("write")
    wo = get_scoped(s, StudioWorkOrder, p, work_order_id, "WORK_ORDER_NOT_FOUND")
    if wo.status not in ("REUSE_CHECK", "PROMPT_REVIEW", "GENERATION_QUEUED", "GENERATING", "FAILED"):
        raise StudioError("WORK_ORDER_STATE", f"Cannot generate for a work order in status {wo.status}.", 409)
    prompt = get_scoped(s, StudioPromptArtifact, p, prompt_artifact_id, "PROMPT_NOT_FOUND")
    if prompt.work_order_id != wo.id:
        raise StudioError("PROMPT_MISMATCH", "The prompt belongs to another work order.", 409)
    if approvals.prompt_review_status(s, prompt.id, prompt.prompt_hash) != "APPROVED":
        raise StudioError("PROMPT_NOT_APPROVED", "The exact prompt hash must be approved before generation.", 409)
    cap = _capability(s, p, capability_code, "IMAGE")
    _require_provider(cap, environ)
    rows = list(s.scalars(select(StudioWorkOrderPanel).where(StudioWorkOrderPanel.work_order_id == wo.id).order_by(StudioWorkOrderPanel.panel_code)))
    wanted = {x.panel_code for x in rows if x.required and x.status == "MISSING"}
    if panels is not None:
        unknown = set(panels) - {x.panel_code for x in rows}
        if unknown:
            raise StudioError("UNKNOWN_PANEL", f"Panels not in this work order: {sorted(unknown)}", 422)
        wanted &= set(panels)
    created, skipped = [], []
    for code in sorted(c.panel_code for c in rows):
        if code not in wanted:
            skipped.append({"panel_code": code, "reason": "NOT_MISSING"})
            continue
        busy = s.scalar(select(StudioGenerationJob.id).where(
            StudioGenerationJob.work_order_id == wo.id, StudioGenerationJob.panel_code == code,
            StudioGenerationJob.status.in_((*ACTIVE, "SUCCEEDED"))))
        if busy:
            skipped.append({"panel_code": code, "reason": "ALREADY_GENERATING_OR_DONE"})
            continue
        params = {"aspect": aspect, "panel_code": code, "model_id": cap.model_id, "model_version": cap.model_version, "candidate_count": 1}
        key = f"panel:{wo.id}:{code}:{prompt.prompt_hash}:{cap.model_id}:{d.hash_json(params)}"
        refs = [{"role": "parent", **r} for r in (_j(wo.requirements_json).get("parent_refs") or [])]
        result, _ = _create_job(s, p, cap=cap, campaign_id=wo.campaign_id, shot_id=None, work_order_id=wo.id, panel_code=code, prompt=prompt,
                                approval_request_id=None, params=params, references=refs, idempotency_key=key)
        created.append(result)
    if created:
        wo.status = "GENERATING"
        wo.updated_at = d.now_iso()
    return {"work_order_id": wo.id, "jobs": created, "skipped": skipped}


# --------------------------------------------------------------------------- operator actions
def cancel_job(s: Session, p: Principal, job_id: str) -> dict[str, Any]:
    p.require("write")
    job = get_scoped(s, StudioGenerationJob, p, job_id, "GENERATION_JOB_NOT_FOUND")
    if job.status in TERMINAL:
        raise StudioError("JOB_FINISHED", "The job already finished.", 409)
    if job.status in ("CREATED", "VALIDATED", "BUDGET_RESERVED"):
        set_status(s, job, "CANCELLED")
        _release(s, job)
    else:
        # The provider may already be working (and charging): request cancellation, settle when the provider reports the outcome.
        set_status(s, job, "CANCEL_REQUESTED")
    audit(s, p, "generation.cancel", "generation_job", job.id, {"status": job.status})
    return job_dict(s, job)


def manual_reconcile(s: Session, p: Principal, job_id: str, *, resolution: str, reason: str, provider_job_id: str | None = None) -> dict[str, Any]:
    p.require("admin")
    job = get_scoped(s, StudioGenerationJob, p, job_id, "GENERATION_JOB_NOT_FOUND")
    if job.status not in ("MANUAL_RECONCILIATION", "SUBMIT_UNKNOWN"):
        raise StudioError("JOB_STATE", "Only an unresolved submission can be reconciled manually.", 409)
    if not reason.strip():
        raise StudioError("REASON_REQUIRED", "A reason is required.", 422)
    intent = s.scalars(select(StudioSubmissionIntent).where(StudioSubmissionIntent.job_id == job.id).order_by(StudioSubmissionIntent.attempt_no.desc())).first()
    cap = s.scalar(select(StudioCapability).where(StudioCapability.workspace_id == job.workspace_id, StudioCapability.code == job.capability_code))
    if resolution == "ACCEPTED":
        if not provider_job_id:
            raise StudioError("PROVIDER_JOB_REQUIRED", "provider_job_id is required when the provider accepted the job.", 422)
        attach_accepted(s, job, intent, cap.provider_id, provider_job_id, via="MANUAL")
    elif resolution == "NOT_ACCEPTED":
        intent.status, intent.updated_at = "NOT_ACCEPTED", d.now_iso()
        set_status(s, job, "BUDGET_RESERVED", next_action_at=d.now_iso(), error_code=None)
    else:
        raise StudioError("INVALID_RESOLUTION", "resolution must be ACCEPTED or NOT_ACCEPTED.", 422)
    audit(s, p, "generation.manual_reconcile", "generation_job", job.id, {"resolution": resolution, "reason": reason, "provider_job_id": provider_job_id})
    return job_dict(s, job)


def retry_collect(s: Session, p: Principal, job_id: str) -> dict[str, Any]:
    p.require("write")
    job = get_scoped(s, StudioGenerationJob, p, job_id, "GENERATION_JOB_NOT_FOUND")
    if job.status != "COLLECTING":
        raise StudioError("JOB_STATE", "Only a job waiting to collect its output can be retried.", 409)
    job.collect_failures, job.next_action_at, job.error_code, job.updated_at = 0, d.now_iso(), None, d.now_iso()
    audit(s, p, "generation.retry_collect", "generation_job", job.id, {})
    return job_dict(s, job)


# --------------------------------------------------------------------------- provider outcome handling (shared by worker and webhook)
def attach_accepted(s: Session, job: StudioGenerationJob, intent: StudioSubmissionIntent | None, provider_id: str, provider_job_id: str, *,
                    via: str, provider_request_id: str | None = None, summary: dict[str, Any] | None = None) -> StudioProviderTask:
    clash = s.scalar(select(StudioProviderAttempt).where(StudioProviderAttempt.provider_id == provider_id, StudioProviderAttempt.provider_job_id == provider_job_id))
    if clash is not None and clash.job_id != job.id:
        raise StudioError("PROVIDER_JOB_CLAIMED", "That provider job already belongs to another generation job.", 409)
    now = d.now_iso()
    attempt_no = intent.attempt_no if intent else job.attempt_count
    attempt = StudioProviderAttempt(id=d.new_id(), job_id=job.id, attempt_no=attempt_no, provider_id=provider_id, provider_request_id=provider_request_id,
                                    provider_job_id=provider_job_id, outcome="ACCEPTED", request_hash=intent.request_hash if intent else "",
                                    response_summary_json=d.canonical_json(summary or {}), via=via, submitted_at=now, created_at=now, updated_at=now)
    s.add(attempt)
    s.flush()
    task = StudioProviderTask(id=d.new_id(), job_id=job.id, attempt_id=attempt.id, provider_id=provider_id, provider_job_id=provider_job_id,
                              status="QUEUED", status_rank=1, created_at=now, updated_at=now)
    s.add(task)
    if intent is not None:
        intent.status, intent.updated_at = "ACCEPTED", now
    set_status(s, job, "SUBMITTED", next_action_at=iso(utcnow() + timedelta(seconds=POLL_INTERVAL_S)), error_code=None)
    s.flush()
    for event in s.scalars(select(StudioProviderEvent).where(StudioProviderEvent.provider_id == provider_id,
                                                              StudioProviderEvent.provider_job_id == provider_job_id,
                                                              StudioProviderEvent.outcome == "ORPHAN").order_by(StudioProviderEvent.created_at)):
        payload = _j(event.payload_json)
        event.outcome = apply_status(s, job, task, payload["status"], raw_status=payload.get("raw_status", ""), output_url=payload.get("output_url"),
                                     cost_fen=payload.get("cost_fen"), error_code=payload.get("error_code"))
    return task


def apply_status(s: Session, job: StudioGenerationJob, task: StudioProviderTask, status: str, *, raw_status: str = "", output_url: str | None = None,
                 cost_fen: int | None = None, error_code: str | None = None) -> str:
    """Monotonic task update. Returns APPLIED, or STALE for an out-of-order / repeated report."""

    rank = ad.STATUS_RANK[status]
    now = d.now_iso()
    if task.status_rank == 3 or rank <= task.status_rank:
        return "STALE"
    task.status, task.status_rank, task.raw_status, task.updated_at = status, rank, raw_status, now
    if output_url:
        task.output_url = output_url
    if cost_fen is not None:
        task.cost_fen = cost_fen
    if error_code:
        task.error_code = error_code
    cap = s.scalar(select(StudioCapability).where(StudioCapability.workspace_id == job.workspace_id, StudioCapability.code == job.capability_code))
    if status == "RUNNING" and job.status == "SUBMITTED":
        set_status(s, job, "RUNNING")
    elif status == "SUCCEEDED":
        actual, basis = (task.cost_fen, "PROVIDER_REPORTED") if task.cost_fen is not None else (job.estimated_fen, "ESTIMATED_AT_RESERVATION")
        settle(s, job, actual_fen=actual, basis=basis, reference=task.provider_job_id, provider_id=task.provider_id, model_id=cap.model_id)
        if job.status in ("SUBMITTED", "RUNNING", "CANCEL_REQUESTED"):
            set_status(s, job, "COLLECTING", next_action_at=now, error_code=None)
    elif status in ("FAILED", "CANCELLED"):
        actual, basis = (task.cost_fen, "PROVIDER_REPORTED") if task.cost_fen is not None else (0, "UNREPORTED_NO_CHARGE_ASSUMED")
        settle(s, job, actual_fen=actual, basis=basis, reference=task.provider_job_id, provider_id=task.provider_id, model_id=cap.model_id)
        record_final(s, job, cap, status="FAILED", actual_fen=actual, basis=basis, error_code=error_code or ("CANCELLED" if status == "CANCELLED" else "PROVIDER_FAILED"))
        set_status(s, job, "CANCELLED" if status == "CANCELLED" else "FAILED", error_code=error_code or status, next_action_at=None)
    return "APPLIED"


def record_final(s: Session, job: StudioGenerationJob, cap: StudioCapability, *, status: str, actual_fen: int, basis: str, error_code: str | None = None,
                 output_key: str | None = None, output_hash: str | None = None, output_info: dict[str, Any] | None = None) -> StudioGenerationRecord:
    now = d.now_iso()
    row = StudioGenerationRecord(
        id=d.new_id(), workspace_id=job.workspace_id, job_id=job.id, operation_type=job.operation_type, provider_id=cap.provider_id, model_id=cap.model_id,
        model_version=cap.model_version, prompt_hash=job.prompt_hash, params_json=job.params_json, references_json=job.references_json,
        estimated_fen=job.estimated_fen, actual_fen=actual_fen, cost_basis=basis, duration_ms=(_j(job.params_json) or {}).get("duration_ms"),
        output_storage_key=output_key, output_hash=output_hash, output_info_json=d.canonical_json(output_info or {}), status=status,
        error_code=error_code, created_at=now, updated_at=now)
    s.add(row)
    s.flush()
    return row


def provider_events_for_webhook(s: Session, provider_id: str, *, event_id: str, provider_job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    status = str(payload.get("status", "")).upper()
    if status not in ad.STATUS_RANK:
        raise StudioError("INVALID_EVENT_STATUS", "Unknown event status.", 422)
    if s.scalar(select(StudioProviderEvent.id).where(StudioProviderEvent.provider_id == provider_id, StudioProviderEvent.event_id == event_id)):
        return {"result": "DUPLICATE"}
    now = d.now_iso()
    task = s.scalar(select(StudioProviderTask).where(StudioProviderTask.provider_id == provider_id, StudioProviderTask.provider_job_id == provider_job_id))
    outcome = "ORPHAN"
    if task is not None:
        job = s.get(StudioGenerationJob, task.job_id)
        outcome = apply_status(s, job, task, status, raw_status=str(payload.get("raw_status", status)), output_url=payload.get("output_url"),
                               cost_fen=payload.get("cost_fen"), error_code=payload.get("error_code"))
    s.add(StudioProviderEvent(id=d.new_id(), provider_id=provider_id, event_id=event_id, provider_job_id=provider_job_id, status=status, outcome=outcome,
                              payload_hash=d.hash_json(payload), payload_json=d.canonical_json({**payload, "status": status}), created_at=now, updated_at=now))
    return {"result": outcome}
