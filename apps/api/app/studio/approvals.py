"""Approval gates, atomic approve+lock, and prompt artifact review."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.assets import _set_status, snapshot_reference
from app.studio.core import Principal, audit, get_scoped, outbox
from app.studio.errors import StudioError
from app.studio.models import (
    StudioApprovalDecision,
    StudioApprovalRequest,
    StudioArtifact,
    StudioAssetLock,
    StudioAssetVersion,
    StudioBible,
    StudioPromptArtifact,
    StudioShotPackage,
    StudioPromptReview,
)

ARTIFACT_TYPES = ("ASSET_VERSION", "PROMPT_ARTIFACT", "BIBLE_VERSION", "AGENT_ARTIFACT", "SHOT_PACKAGE", "EXTERNAL_ARTIFACT")


def _artifact(s: Session, p: Principal, artifact_type: str, version_id: str) -> tuple[str, str, str]:
    """Return (artifact_id, content_hash, produced_by) for the exact stored artifact version."""

    if artifact_type == "ASSET_VERSION":
        row = get_scoped(s, StudioAssetVersion, p, version_id, "ASSET_VERSION_NOT_FOUND")
        return row.asset_id, row.content_hash, row.created_by
    if artifact_type == "PROMPT_ARTIFACT":
        prompt = get_scoped(s, StudioPromptArtifact, p, version_id, "PROMPT_NOT_FOUND")
        return prompt.id, prompt.prompt_hash, prompt.created_by
    if artifact_type == "BIBLE_VERSION":
        bible = get_scoped(s, StudioBible, p, version_id, "BIBLE_NOT_FOUND")
        return bible.id, bible.content_hash, bible.created_by
    if artifact_type == "SHOT_PACKAGE":
        pkg = get_scoped(s, StudioShotPackage, p, version_id, "SHOT_PACKAGE_NOT_FOUND")
        return pkg.id, pkg.content_hash, pkg.created_by
    if artifact_type == "AGENT_ARTIFACT":
        art = get_scoped(s, StudioArtifact, p, version_id, "ARTIFACT_NOT_FOUND")
        return art.id, art.content_hash, art.created_by
    raise StudioError("UNSUPPORTED_ARTIFACT", "Use request_external_approval for opaque artifacts.", 422)


def request_approval(s: Session, p: Principal, *, gate_code: str, artifact_type: str, artifact_version_id: str,
                     campaign_id: str | None = None, lock_on_approval: bool = False,
                     external: dict[str, str] | None = None) -> dict[str, Any]:
    p.require("write")
    if gate_code not in d.GATES:
        raise StudioError("INVALID_GATE", f"gate_code must be one of {d.GATES}.", 422)
    if artifact_type not in ARTIFACT_TYPES:
        raise StudioError("INVALID_ARTIFACT_TYPE", f"artifact_type must be one of {ARTIFACT_TYPES}.", 422)
    if artifact_type == "EXTERNAL_ARTIFACT":
        if not external or not {"artifact_id", "content_hash", "produced_by"} <= set(external):
            raise StudioError("EXTERNAL_ARTIFACT_FIELDS", "artifact_id, content_hash, produced_by required.", 422)
        artifact_id, content_hash, produced_by = external["artifact_id"], external["content_hash"], external["produced_by"]
    else:
        artifact_id, content_hash, produced_by = _artifact(s, p, artifact_type, artifact_version_id)
    if lock_on_approval and artifact_type != "ASSET_VERSION":
        raise StudioError("LOCK_UNSUPPORTED", "Only asset versions can be locked.", 422)
    now = d.now_iso()
    # A new request for the same gate/artifact supersedes still-pending ones for other versions.
    for old in s.scalars(select(StudioApprovalRequest).where(
            StudioApprovalRequest.workspace_id == p.workspace_id, StudioApprovalRequest.gate_code == gate_code,
            StudioApprovalRequest.artifact_type == artifact_type, StudioApprovalRequest.artifact_id == artifact_id,
            StudioApprovalRequest.status == "PENDING")):
        if old.artifact_version_id == artifact_version_id:
            return request_dict(old)
        old.status, old.updated_at = "SUPERSEDED", now
    row = StudioApprovalRequest(
        id=d.new_id(), workspace_id=p.workspace_id, campaign_id=campaign_id, gate_code=gate_code, artifact_type=artifact_type,
        artifact_id=artifact_id, artifact_version_id=artifact_version_id, content_hash=content_hash, status="PENDING",
        produced_by=produced_by, requested_by=p.user_id, lock_on_approval=int(lock_on_approval), created_at=now, updated_at=now,
    )
    s.add(row)
    s.flush()
    audit(s, p, "approval.request", "approval_request", row.id, {"gate": gate_code, "hash": content_hash})
    outbox(s, p, "approval_request", row.id, "approval.requested", {"gate": gate_code})
    return request_dict(row)


def request_dict(row: StudioApprovalRequest) -> dict[str, Any]:
    return {"id": row.id, "gate_code": row.gate_code, "artifact_type": row.artifact_type, "artifact_id": row.artifact_id,
            "artifact_version_id": row.artifact_version_id, "content_hash": row.content_hash, "status": row.status,
            "produced_by": row.produced_by, "requested_by": row.requested_by, "lock_on_approval": bool(row.lock_on_approval),
            "campaign_id": row.campaign_id, "created_at": row.created_at}


def list_approvals(s: Session, p: Principal, status: str | None = None, gate: str | None = None) -> list[dict[str, Any]]:
    p.require("read")
    query = select(StudioApprovalRequest).where(StudioApprovalRequest.workspace_id == p.workspace_id).order_by(StudioApprovalRequest.created_at)
    if status:
        query = query.where(StudioApprovalRequest.status == status)
    if gate:
        query = query.where(StudioApprovalRequest.gate_code == gate)
    return [request_dict(r) for r in s.scalars(query)]


def get_approval(s: Session, p: Principal, approval_id: str) -> dict[str, Any]:
    p.require("read")
    row = get_scoped(s, StudioApprovalRequest, p, approval_id, "APPROVAL_NOT_FOUND")
    decision = s.scalar(select(StudioApprovalDecision).where(StudioApprovalDecision.approval_request_id == row.id))
    return {**request_dict(row), "decision": None if decision is None else {
        "id": decision.id, "decision": decision.decision, "reviewer_id": decision.reviewer_id, "comment": decision.comment}}


def decide(s: Session, p: Principal, approval_id: str, *, decision: str, artifact_version_id: str,
           content_hash: str, comment: str = "") -> dict[str, Any]:
    """Atomic: re-verify the exact version/hash, record one decision and (if requested) lock, in one transaction."""

    p.require("gate_approve")
    if decision not in d.REVIEW_DECISIONS:
        raise StudioError("INVALID_DECISION", f"decision must be one of {d.REVIEW_DECISIONS}.", 422)
    req = get_scoped(s, StudioApprovalRequest, p, approval_id, "APPROVAL_NOT_FOUND")
    if req.status != "PENDING":
        raise StudioError("APPROVAL_NOT_PENDING", f"Request is {req.status}.", 409)
    if artifact_version_id != req.artifact_version_id or content_hash != req.content_hash:
        raise StudioError("APPROVAL_TARGET_MISMATCH", "Decision must name the exact artifact version and hash.", 409)
    if req.produced_by == p.user_id:
        raise StudioError("SELF_APPROVAL_FORBIDDEN", "Producers cannot approve their own artifact.", 403)
    if req.artifact_type != "EXTERNAL_ARTIFACT":
        _, live_hash, _ = _artifact(s, p, req.artifact_type, req.artifact_version_id)
        if live_hash != req.content_hash:
            raise StudioError("ARTIFACT_CHANGED", "Stored artifact no longer matches the request hash.", 409)
    version = None
    if decision == "APPROVED" and req.artifact_type == "ASSET_VERSION":
        version = s.get(StudioAssetVersion, req.artifact_version_id)
        if req.gate_code in ("ASSET_LOCK", "G2", "G3") or req.lock_on_approval:
            if version.rights_status != "CLEARED":
                raise StudioError("RIGHTS_NOT_CLEARED", "Asset rights must be CLEARED before approval/lock.", 409)
        if req.gate_code == "RIGHTS" and version.rights_status != "CLEARED":
            raise StudioError("RIGHTS_NOT_CLEARED", "Clear rights through the rights review first.", 409)
    now = d.now_iso()
    claimed = s.execute(update(StudioApprovalRequest).where(
        StudioApprovalRequest.id == req.id, StudioApprovalRequest.status == "PENDING").values(status=decision, updated_at=now))
    if claimed.rowcount != 1:
        raise StudioError("APPROVAL_NOT_PENDING", "Request was decided concurrently.", 409)
    dec = StudioApprovalDecision(id=d.new_id(), approval_request_id=req.id, decision=decision, reviewer_id=p.user_id,
                                 artifact_version_id=artifact_version_id, content_hash=content_hash, comment=comment,
                                 created_at=now, updated_at=now)
    s.add(dec)
    s.flush()
    lock_id = None
    if version is not None:
        if req.lock_on_approval:
            s.add(StudioAssetLock(id=d.new_id(), workspace_id=p.workspace_id, asset_version_id=version.id,
                                  content_hash=version.content_hash, approval_decision_id=dec.id, lock_scope="CAMPAIGN",
                                  locked_by=p.user_id, created_at=now, updated_at=now))
            _set_status(s, version, "LOCKED")
            lock_id = True
        else:
            _set_status(s, version, "APPROVED")
    elif decision == "REJECTED" and req.artifact_type == "ASSET_VERSION":
        _set_status(s, s.get(StudioAssetVersion, req.artifact_version_id), "REJECTED")
    audit(s, p, "approval.decide", "approval_request", req.id, {"decision": decision, "locked": bool(lock_id)})
    outbox(s, p, "approval_request", req.id, "approval.decided", {"decision": decision, "gate": req.gate_code, "locked": bool(lock_id)})
    s.flush()
    return {**request_dict(req), "decision": {"id": dec.id, "decision": decision, "reviewer_id": p.user_id}, "locked": bool(lock_id)}


def release_lock(s: Session, p: Principal, asset_version_id: str, reason: str) -> dict[str, Any]:
    p.require("lock")
    version = get_scoped(s, StudioAssetVersion, p, asset_version_id, "ASSET_VERSION_NOT_FOUND")
    lock = s.scalar(select(StudioAssetLock).where(StudioAssetLock.asset_version_id == version.id, StudioAssetLock.released_at.is_(None)))
    if lock is None:
        raise StudioError("NOT_LOCKED", "Version has no active lock.", 409)
    lock.released_at = d.now_iso()
    _set_status(s, version, "APPROVED")
    audit(s, p, "lock.release", "asset_version", version.id, {"reason": reason})
    outbox(s, p, "asset_version", version.id, "asset.lock.released", {"reason": reason})
    return {"asset_version_id": version.id, "status": version.status}


# --------------------------------------------------------------------------- prompts
COMPILER_VERSION = "studio-prompt-compiler/1"


def build_prompt(s: Session, p: Principal, *, template_id: str, template_version: int, template: str,
                 variables: dict[str, Any], references: list[dict[str, Any]] | None = None,
                 work_order_id: str | None = None, parent_prompt_id: str | None = None) -> dict[str, Any]:
    """Deterministic render. References must be locked exact versions; the pinned snapshot is stored with the prompt."""

    p.require("write")
    pinned = [snapshot_reference(s, p, r["asset_version_id"], r.get("panel_code")) for r in (references or [])]
    try:
        body = template.format(**{k: v for k, v in variables.items()})
    except (KeyError, IndexError, ValueError) as error:
        raise StudioError("PROMPT_VARIABLE_MISSING", f"Template variable problem: {error}", 422) from error
    prompt_hash = d.hash_json({"body": body, "refs": pinned, "compiler": COMPILER_VERSION})
    existing = s.scalar(select(StudioPromptArtifact).where(StudioPromptArtifact.workspace_id == p.workspace_id, StudioPromptArtifact.prompt_hash == prompt_hash))
    if existing is not None:
        return prompt_dict(existing)
    now = d.now_iso()
    row = StudioPromptArtifact(id=d.new_id(), workspace_id=p.workspace_id, work_order_id=work_order_id, template_id=template_id,
                               template_version=template_version, body=body, prompt_hash=prompt_hash,
                               variables_json=d.canonical_json(variables), reference_versions_json=d.canonical_json(pinned),
                               compiler_version=COMPILER_VERSION, parent_prompt_id=parent_prompt_id, created_by=p.user_id,
                               created_at=now, updated_at=now)
    s.add(row)
    s.flush()
    audit(s, p, "prompt.build", "prompt", row.id, {"hash": prompt_hash})
    outbox(s, p, "prompt", row.id, "prompt.built", {"hash": prompt_hash})
    return prompt_dict(row)


def prompt_dict(row: StudioPromptArtifact) -> dict[str, Any]:
    return {"id": row.id, "template_id": row.template_id, "template_version": row.template_version, "body": row.body,
            "body_storage_key": row.body_storage_key, "prompt_hash": row.prompt_hash, "context_hash": row.context_hash,
            "variables": json.loads(row.variables_json),
            "references": json.loads(row.reference_versions_json), "compiler_version": row.compiler_version,
            "review_policy": row.review_policy,
            "policy_decision": json.loads(row.policy_decision_json) if row.policy_decision_json else None,
            "parent_prompt_id": row.parent_prompt_id, "created_by": row.created_by}


def get_prompt(s: Session, p: Principal, prompt_id: str) -> dict[str, Any]:
    p.require("read")
    row = get_scoped(s, StudioPromptArtifact, p, prompt_id, "PROMPT_NOT_FOUND")
    reviews = s.scalars(select(StudioPromptReview).where(StudioPromptReview.prompt_artifact_id == row.id))
    return {**prompt_dict(row), "review_status": prompt_review_status(s, row.id, row.prompt_hash),
            "reviews": [{"reviewer_id": r.reviewer_id, "decision": r.decision, "reason": r.reason} for r in reviews]}


def review_prompt(s: Session, p: Principal, prompt_id: str, *, prompt_hash: str, decision: str, reason: str = "") -> dict[str, Any]:
    p.require("prompt_review")
    row = get_scoped(s, StudioPromptArtifact, p, prompt_id, "PROMPT_NOT_FOUND")
    if prompt_hash != row.prompt_hash:
        raise StudioError("PROMPT_HASH_MISMATCH", "Review must name the exact prompt hash.", 409)
    if decision not in d.REVIEW_DECISIONS:
        raise StudioError("INVALID_DECISION", f"decision must be one of {d.REVIEW_DECISIONS}.", 422)
    if row.created_by == p.user_id:
        raise StudioError("SELF_APPROVAL_FORBIDDEN", "Prompt producers cannot review their own prompt.", 403)
    if s.scalar(select(StudioPromptReview).where(StudioPromptReview.prompt_artifact_id == row.id, StudioPromptReview.reviewer_id == p.user_id)):
        raise StudioError("ALREADY_REVIEWED", "Reviewer already decided on this prompt.", 409)
    now = d.now_iso()
    s.add(StudioPromptReview(id=d.new_id(), prompt_artifact_id=row.id, prompt_hash=row.prompt_hash, decision=decision,
                             reviewer_id=p.user_id, reason=reason, created_at=now, updated_at=now))
    audit(s, p, "prompt.review", "prompt", row.id, {"decision": decision})
    s.flush()
    return {"prompt_id": row.id, "review_status": prompt_review_status(s, row.id, row.prompt_hash)}


def prompt_review_status(s: Session, prompt_id: str, prompt_hash: str) -> str:
    decisions = [r.decision for r in s.scalars(select(StudioPromptReview).where(
        StudioPromptReview.prompt_artifact_id == prompt_id, StudioPromptReview.prompt_hash == prompt_hash))]
    if "REJECTED" in decisions:
        return "REJECTED"
    if "CHANGES_REQUESTED" in decisions:
        return "CHANGES_REQUESTED"
    return "APPROVED" if "APPROVED" in decisions else "PENDING"


def revise_prompt(s: Session, p: Principal, prompt_id: str, *, body: str) -> dict[str, Any]:
    """Editing never mutates: it creates a new artifact whose parent is the edited one."""

    p.require("write")
    parent = get_scoped(s, StudioPromptArtifact, p, prompt_id, "PROMPT_NOT_FOUND")
    refs = json.loads(parent.reference_versions_json)
    prompt_hash = d.hash_json({"body": body, "refs": refs, "compiler": COMPILER_VERSION})
    existing = s.scalar(select(StudioPromptArtifact).where(StudioPromptArtifact.workspace_id == p.workspace_id, StudioPromptArtifact.prompt_hash == prompt_hash))
    if existing is not None:
        return prompt_dict(existing)
    now = d.now_iso()
    row = StudioPromptArtifact(id=d.new_id(), workspace_id=p.workspace_id, work_order_id=parent.work_order_id, template_id=parent.template_id,
                               template_version=parent.template_version, body=body, prompt_hash=prompt_hash,
                               variables_json=parent.variables_json, reference_versions_json=parent.reference_versions_json,
                               compiler_version=COMPILER_VERSION, parent_prompt_id=parent.id, created_by=p.user_id, created_at=now, updated_at=now)
    s.add(row)
    s.flush()
    audit(s, p, "prompt.revise", "prompt", row.id, {"parent": parent.id})
    return prompt_dict(row)
