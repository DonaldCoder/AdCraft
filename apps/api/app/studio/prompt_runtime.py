"""5.6 Prompt Runtime & Review Policy Engine.

9-step deterministic pipeline:
1. Read WorkOrder
2. Read pinned Bible / Asset Version snapshots
3. Build Prompt Context from Panel Plan
4. Expand template variables
5. Check required fields and forbidden content
6. Create Prompt Artifact (body stored independently in ObjectStorage)
7. Compute prompt_hash, context_hash, compiler_version
8. Evaluate Review Policy (REVIEW_REQUIRED / AUTO_REVIEW / POLICY_AUTO_APPROVE)
9. Gate GenerationJob creation; auto-review can NEVER override PRODUCT_FACT, CLAIM, RIGHTS, or G4.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.studio import approvals
from app.studio import domain as d
from app.studio.assets import snapshot_reference
from app.studio.core import Principal, audit, get_scoped, outbox
from app.studio.errors import StudioError
from app.studio.models import (
    StudioBible,
    StudioPromptArtifact,
    StudioPromptReview,
    StudioWorkOrder,
    StudioWorkOrderPanel,
)
from app.studio.storage import ObjectStorage

PROMPT_RUNTIME_COMPILER_VERSION = "studio-prompt-runtime/2"
PROTECTED_DOMAINS = ("PRODUCT_FACT", "CLAIM", "RIGHTS", "G4")
DEFAULT_FORBIDDEN_TERMS = (
    "repaint label",
    "fabricate claim",
    "unverified medical claim",
    "ignore rights",
)


def _evaluate_review_policy(
    *,
    policy: str,
    body: str,
    risk_level: str,
    protected_domains_touched: list[str],
    rule_warnings: list[str],
) -> dict[str, Any]:
    if policy not in d.PROMPT_REVIEW_POLICIES:
        raise StudioError("INVALID_REVIEW_POLICY", f"review_policy must be one of {d.PROMPT_REVIEW_POLICIES}.", 422)

    touched = [dom for dom in protected_domains_touched if dom in PROTECTED_DOMAINS]
    decision: dict[str, Any] = {
        "policy": policy,
        "risk_level": risk_level,
        "protected_domains_touched": touched,
        "rule_warnings": rule_warnings,
        "auto_approved": False,
        "requires_human_review": True,
        "reason": "",
    }

    if touched:
        decision["reason"] = (
            f"Auto-review cannot override protected domains ({', '.join(touched)}); human review is mandatory."
        )
        return decision

    if policy == "REVIEW_REQUIRED":
        decision["reason"] = "Default POC policy requires explicit human prompt review."
        return decision

    if policy == "AUTO_REVIEW":
        if rule_warnings or risk_level != "LOW":
            decision["reason"] = "Automated checks flagged warnings or non-low risk; escalated to human review."
        else:
            decision["reason"] = "Automated checks passed; human review still permitted/required before generation."
        return decision

    # POLICY_AUTO_APPROVE: only for low-risk prompts with zero warnings and zero protected domains
    if risk_level == "LOW" and not rule_warnings and len(body.strip()) >= 12:
        decision["auto_approved"] = True
        decision["requires_human_review"] = False
        decision["reason"] = "Low-risk prompt passed all automated policy rules; auto-approved with audit record."
    else:
        decision["reason"] = "POLICY_AUTO_APPROVE conditions not met (requires LOW risk and zero warnings); escalated to human review."
    return decision


def compile_work_order_prompt(
    s: Session,
    p: Principal,
    storage: ObjectStorage | None,
    work_order_id: str,
    *,
    template_id: str,
    template_version: int = 1,
    template: str,
    bible_version_ids: list[str] | None = None,
    panel_plan: list[dict[str, Any]] | None = None,
    extra_variables: dict[str, Any] | None = None,
    required_fields: list[str] | None = None,
    forbidden_terms: list[str] | None = None,
    risk_level: str = "LOW",
    protected_domains_touched: list[str] | None = None,
    review_policy_override: str | None = None,
) -> dict[str, Any]:
    """Execute the 9-step Prompt Runtime for a WorkOrder."""

    p.require("write")

    # Step 1: Read WorkOrder
    wo = get_scoped(s, StudioWorkOrder, p, work_order_id, "WORK_ORDER_NOT_FOUND")
    if wo.status in ("CANCELLED", "SUPERSEDED"):
        raise StudioError("WORK_ORDER_CLOSED", f"Cannot compile prompt for work order in status {wo.status}.", 409)

    policy = review_policy_override or wo.review_policy or "REVIEW_REQUIRED"
    if policy not in d.PROMPT_REVIEW_POLICIES:
        raise StudioError("INVALID_REVIEW_POLICY", f"review_policy must be one of {d.PROMPT_REVIEW_POLICIES}.", 422)

    wo.status = "PROMPT_DRAFT"
    wo.updated_at = d.now_iso()

    # Step 2: Read pinned Bible / Asset Version snapshots
    pinned_bibles: list[dict[str, Any]] = []
    for bid in bible_version_ids or []:
        bible = get_scoped(s, StudioBible, p, bid, "BIBLE_NOT_FOUND")
        pinned_bibles.append({
            "bible_id": bible.id,
            "bible_type": bible.bible_type,
            "key": bible.key,
            "version_no": bible.version_no,
            "content_hash": bible.content_hash,
            "content": json.loads(bible.content_json),
        })

    req = json.loads(wo.requirements_json or "{}")
    input_refs = json.loads(wo.input_refs_json or "[]")
    raw_refs = input_refs or (req.get("parent_refs") or [])
    pinned_assets: list[dict[str, Any]] = []
    for ref in raw_refs:
        ver_id = ref.get("asset_version_id") or ref.get("version_id")
        if ver_id:
            pinned_assets.append(snapshot_reference(s, p, ver_id, ref.get("panel_code"), require_locked=False))

    # Step 3: Build Prompt Context from Panel Plan
    wo_panels = list(s.scalars(select(StudioWorkOrderPanel).where(StudioWorkOrderPanel.work_order_id == wo.id).order_by(StudioWorkOrderPanel.panel_code)))
    resolved_panel_plan = panel_plan or [
        {"panel_code": x.panel_code, "status": x.status, "required": bool(x.required)} for x in wo_panels
    ]
    prompt_context = {
        "work_order_id": wo.id,
        "asset_type": wo.asset_type,
        "operation": wo.operation,
        "specialist_agent": wo.specialist_agent,
        "bibles": [{"bible_id": b["bible_id"], "content_hash": b["content_hash"]} for b in pinned_bibles],
        "assets": pinned_assets,
        "panel_plan": resolved_panel_plan,
        "extra_variables": extra_variables or {},
    }
    context_hash = d.hash_json(prompt_context)

    # Step 4: Expand template variables
    variables: dict[str, Any] = {
        "asset_type": wo.asset_type,
        "operation": wo.operation,
        "panels": ", ".join(item["panel_code"] for item in resolved_panel_plan),
        "specialist_agent": wo.specialist_agent or "A0",
        **(extra_variables or {}),
    }
    for b in pinned_bibles:
        variables[f"bible_{b['bible_type'].lower()}"] = json.dumps(b["content"], ensure_ascii=False, sort_keys=True)

    # Step 5: Check required fields and forbidden content
    missing_fields = [f for f in (required_fields or []) if not str(variables.get(f, "")).strip()]
    if missing_fields:
        raise StudioError(
            "PROMPT_REQUIRED_FIELDS_MISSING",
            f"Prompt context missing required fields: {missing_fields}",
            422,
            missing=missing_fields,
        )

    try:
        body = template.format(**variables)
    except (KeyError, IndexError, ValueError) as error:
        raise StudioError("PROMPT_VARIABLE_MISSING", f"Template variable problem: {error}", 422) from error

    lower_body = body.lower()
    forbidden_list = list(DEFAULT_FORBIDDEN_TERMS) + list(forbidden_terms or [])
    matched_forbidden = [term for term in forbidden_list if term.lower() in lower_body]
    if matched_forbidden:
        raise StudioError(
            "PROMPT_FORBIDDEN_CONTENT",
            f"Compiled prompt contains forbidden content: {matched_forbidden}",
            422,
            forbidden=matched_forbidden,
        )

    # Step 6 & 7: Compute hashes & store Prompt Artifact body independently in ObjectStorage
    prompt_hash = d.hash_json({
        "body": body,
        "refs": pinned_assets,
        "context_hash": context_hash,
        "compiler": PROMPT_RUNTIME_COMPILER_VERSION,
    })
    body_storage_key = f"workspaces/{p.workspace_id}/prompts/{prompt_hash.replace('sha256:', '')}.txt"
    if storage is not None:
        storage.put(body_storage_key, body.encode("utf-8"))

    # Step 8: Evaluate Review Policy
    rule_warnings: list[str] = []
    if len(body.strip()) < 12:
        rule_warnings.append("PROMPT_TOO_SHORT")
    policy_decision = _evaluate_review_policy(
        policy=policy,
        body=body,
        risk_level=risk_level,
        protected_domains_touched=list(protected_domains_touched or []),
        rule_warnings=rule_warnings,
    )

    existing = s.scalar(
        select(StudioPromptArtifact).where(
            StudioPromptArtifact.workspace_id == p.workspace_id,
            StudioPromptArtifact.prompt_hash == prompt_hash,
        )
    )
    now = d.now_iso()
    if existing is not None:
        row = existing
    else:
        row = StudioPromptArtifact(
            id=d.new_id(),
            workspace_id=p.workspace_id,
            work_order_id=wo.id,
            template_id=template_id,
            template_version=template_version,
            body=body,
            body_storage_key=body_storage_key,
            prompt_hash=prompt_hash,
            context_hash=context_hash,
            variables_json=d.canonical_json(variables),
            reference_versions_json=d.canonical_json(pinned_assets),
            compiler_version=PROMPT_RUNTIME_COMPILER_VERSION,
            review_policy=policy,
            policy_decision_json=d.canonical_json(policy_decision),
            created_by=p.user_id,
            created_at=now,
            updated_at=now,
        )
        s.add(row)
        s.flush()

    # Step 9: Record policy auto-approval if eligible, and advance WorkOrder status
    if policy_decision["auto_approved"]:
        already = s.scalar(
            select(StudioPromptReview).where(
                StudioPromptReview.prompt_artifact_id == row.id,
                StudioPromptReview.reviewer_id == "POLICY_ENGINE",
            )
        )
        if already is None:
            s.add(
                StudioPromptReview(
                    id=d.new_id(),
                    prompt_artifact_id=row.id,
                    prompt_hash=row.prompt_hash,
                    decision="APPROVED",
                    reviewer_id="POLICY_ENGINE",
                    reason=policy_decision["reason"],
                    created_at=now,
                    updated_at=now,
                )
            )
        wo.status = "GENERATION_QUEUED"
    else:
        wo.status = "PROMPT_REVIEW"
    wo.updated_at = now

    audit(
        s,
        p,
        "prompt.runtime.compile",
        "prompt",
        row.id,
        {"work_order_id": wo.id, "prompt_hash": prompt_hash, "context_hash": context_hash, "policy": policy, "auto_approved": policy_decision["auto_approved"]},
    )
    outbox(
        s,
        p,
        "prompt",
        row.id,
        "prompt.compiled",
        {"work_order_id": wo.id, "prompt_hash": prompt_hash, "auto_approved": policy_decision["auto_approved"]},
    )
    s.flush()

    return {
        **approvals.prompt_dict(row),
        "work_order_id": wo.id,
        "work_order_status": wo.status,
        "review_status": approvals.prompt_review_status(s, row.id, row.prompt_hash),
    }
