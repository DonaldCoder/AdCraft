"""Director workflow brain. State lives in the DB; `advance` is idempotent and safe to call after any restart.

A0 BriefAnalysis -> A1 || A2 -> A0 ResearchEvaluation -> A3 (3 treatments) -> A0 CreativeDecisionPack
-> RP-1 (PRODUCT_FACT + CLAIM human approval) -> human TreatmentSelection + G1 -> A0 DirectorPackage
-> server-validated AssetWorkOrderPlan -> work orders + reuse check -> A4/A5/A6 only for gaps.
m3 (on editor request, from locked assets): A7 ActionBlueprint -> A8 Storyboard/ShotPackageSet -> scenes, shots, shot package v1.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.studio import approvals
from app.studio import assets as asset_svc
from app.studio import domain as d
from app.studio.agents import runtime as rt
from app.studio.agents.registry import ASSET_AGENT, ensure_bindings
from app.studio.core import Principal, audit, get_scoped
from app.studio.errors import StudioError
from app.studio.identity import service_principal
from app.studio.models import (
    StudioAgentTask,
    StudioApprovalRequest,
    StudioArtifact,
    StudioCampaign,
    StudioWorkflowRun,
)
from app.studio.shots import profile as prof
from app.studio.shots import service as shots_svc

AGENT_FOR_PLAN_TYPE = ASSET_AGENT
TASK_FOR_AGENT = {"A4": "PERSONA", "A5": "SCENE", "A6": "PRODUCT_VISUAL"}


def _task(s: Session, campaign_id: str, key: str) -> StudioAgentTask | None:
    return s.scalar(select(StudioAgentTask).where(StudioAgentTask.campaign_id == campaign_id, StudioAgentTask.idempotency_key == key))


def _ok(t: StudioAgentTask | None) -> bool:
    return t is not None and t.status == "SUCCEEDED"


def _out(s: Session, task: StudioAgentTask, artifact_type: str) -> StudioArtifact:
    for ref in json.loads(task.output_refs_json):
        if ref["artifact_type"] == artifact_type:
            return s.get(StudioArtifact, ref["artifact_id"])
    raise StudioError("ARTIFACT_MISSING", f"{artifact_type} missing on task {task.id}.", 409)


def _ref(a: StudioArtifact, **extra: Any) -> dict[str, Any]:
    return {"kind": "artifact", "artifact_id": a.id, "artifact_type": a.artifact_type, "content_hash": a.content_hash, **extra}


def _flow(s: Session, campaign: StudioCampaign) -> StudioWorkflowRun:
    row = s.scalar(select(StudioWorkflowRun).where(StudioWorkflowRun.campaign_id == campaign.id, StudioWorkflowRun.workflow_type == "CampaignWorkflow"))
    if row is None:
        now = d.now_iso()
        row = StudioWorkflowRun(id=d.new_id(), workspace_id=campaign.workspace_id, campaign_id=campaign.id, workflow_id=f"campaign-{campaign.id}",
                                workflow_type="CampaignWorkflow", definition_version="1", stage="STARTED", status="RUNNING", created_at=now, updated_at=now)
        s.add(row)
        s.flush()
    return row


def validate_plan(s: Session, campaign: StudioCampaign, plan: dict[str, Any]) -> list[str]:
    """Server-side checks the model cannot waive: type->agent mapping, acyclic DAG, budget cap."""

    errors: list[str] = []
    items = plan["items"]
    ids = [i["item_id"] for i in items]
    if len(ids) != len(set(ids)):
        errors.append("DUPLICATE_ITEM_ID")
    for i in items:
        if i["asset_type"] not in d.ASSET_TYPES:
            errors.append(f"UNKNOWN_ASSET_TYPE:{i['asset_type']}")
        elif AGENT_FOR_PLAN_TYPE.get(i["asset_type"]) != i["agent_id"]:
            errors.append(f"AGENT_MISMATCH:{i['item_id']}")
        if any(dep not in ids for dep in i["depends_on"]):
            errors.append(f"UNKNOWN_DEPENDENCY:{i['item_id']}")
    graph = {i["item_id"]: list(i["depends_on"]) for i in items}
    state: dict[str, int] = {}

    def cyclic(node: str) -> bool:
        if state.get(node) == 1:
            return True
        if state.get(node) == 2 or node not in graph:
            return False
        state[node] = 1
        found = any(cyclic(n) for n in graph[node])
        state[node] = 2
        return found

    if any(cyclic(n) for n in graph):
        errors.append("DEPENDENCY_CYCLE")
    total = sum(i["estimated_cost_fen"] for i in items)
    if total > campaign.budget_limit_fen:
        errors.append(f"BUDGET_EXCEEDED:{total}>{campaign.budget_limit_fen}")
    return errors


def advance(s: Session, campaign_id: str) -> dict[str, Any]:
    """Create whatever is now due. Returns ready task ids plus a coarse state for the workflow loop."""

    campaign = s.get(StudioCampaign, campaign_id)
    if campaign is None:
        raise StudioError("CAMPAIGN_NOT_FOUND", "Campaign not found.", 404)
    p = service_principal(s, campaign.workspace_id)
    ensure_bindings(s, campaign)
    flow = _flow(s, campaign)
    state = json.loads(flow.state_json)

    def mk(agent: str, ttype: str, key: str, deps: list[tuple[str, str | None]] | None = None, refs: list[dict[str, Any]] | None = None,
           params: dict[str, Any] | None = None, stage: str | None = None) -> StudioAgentTask:
        out = rt.create_task(s, p, campaign_id=campaign_id, agent_id=agent, task_type=ttype, depends_on=deps, input_refs=refs,
                             params=params, idempotency_key=f"{campaign_id}:{key}", stage=stage or key)
        return s.get(StudioAgentTask, out["id"])

    def stage(name: str, status: str = "RUNNING", **extra: Any) -> dict[str, Any]:
        if flow.stage != name or flow.status != status or extra:
            flow.stage, flow.status, flow.updated_at = name, status, d.now_iso()
            flow.state_json = d.canonical_json({**state, **extra})
        ready = [t.id for t in s.scalars(select(StudioAgentTask).where(StudioAgentTask.campaign_id == campaign_id, StudioAgentTask.status == "READY"))]
        return {"stage": name, "status": status, "ready": ready, "state": json.loads(flow.state_json)}

    failed = s.scalars(select(StudioAgentTask).where(StudioAgentTask.campaign_id == campaign_id,
                                                      StudioAgentTask.status.in_(("CONTRACT_FAILED", "DEAD_LETTER", "FAILED", "WAITING_INPUT")))).first()
    if failed is not None:
        return stage(flow.stage, "BLOCKED", blocked_task=failed.id, blocked_code=failed.last_error_code)

    brief = mk("A0", "BRIEF_ANALYSIS", "brief_analysis")
    if not _ok(brief):
        return stage("BRIEF_ANALYSIS")
    a1 = mk("A1", "PRODUCT_TRUTH", "product_truth", [(brief.id, None)])
    a2 = mk("A2", "AUDIENCE", "audience", [(brief.id, None)])
    if not (_ok(a1) and _ok(a2)):
        return stage("RESEARCH")
    evaluation = mk("A0", "RESEARCH_EVALUATION", "research_evaluation", [(a1.id, None), (a2.id, None)])
    if not _ok(evaluation):
        return stage("RESEARCH_EVALUATION")
    a3 = mk("A3", "TREATMENTS", "treatments", [(a1.id, None), (a2.id, None), (evaluation.id, None)])
    if not _ok(a3):
        return stage("TREATMENTS")
    decision = mk("A0", "CREATIVE_DECISION", "creative_decision", [(a3.id, None), (a1.id, None), (evaluation.id, None)])
    if not _ok(decision):
        return stage("CREATIVE_DECISION")

    # RP-1: facts and claims need a human other than the producer before anything is requested for G1.
    ledger, claims = _out(s, a1, "FactLedger"), _out(s, a1, "ClaimRegister")
    rp1: dict[str, str] = {}
    for gate, art in (("PRODUCT_FACT", ledger), ("CLAIM", claims)):
        existing = s.scalars(select(StudioApprovalRequest).where(
            StudioApprovalRequest.workspace_id == campaign.workspace_id, StudioApprovalRequest.gate_code == gate,
            StudioApprovalRequest.artifact_version_id == art.id).order_by(StudioApprovalRequest.created_at.desc())).first()
        if existing is None:
            existing = s.get(StudioApprovalRequest, approvals.request_approval(
                s, p, gate_code=gate, artifact_type="AGENT_ARTIFACT", artifact_version_id=art.id, campaign_id=campaign_id)["id"])
        rp1[gate] = existing.status
    if set(rp1.values()) != {"APPROVED"}:
        return stage("RP1_REVIEW", "WAITING_HUMAN", rp1=rp1, awaiting="PRODUCT_FACT+CLAIM approval")
    state["rp1"] = rp1

    selection = s.scalars(select(StudioArtifact).where(StudioArtifact.campaign_id == campaign_id, StudioArtifact.artifact_type == "TreatmentSelection")
                          .order_by(StudioArtifact.created_at.desc(), StudioArtifact.id.desc())).first()
    if selection is None:
        return stage("TREATMENT_SELECTION", "WAITING_HUMAN", awaiting="TreatmentSelection by an editor")
    g1 = s.scalars(select(StudioApprovalRequest).where(StudioApprovalRequest.gate_code == "G1", StudioApprovalRequest.artifact_version_id == selection.id,
                                                       StudioApprovalRequest.workspace_id == campaign.workspace_id)).first()
    if g1 is None:
        g1 = s.get(StudioApprovalRequest, approvals.request_approval(s, p, gate_code="G1", artifact_type="AGENT_ARTIFACT",
                                                                    artifact_version_id=selection.id, campaign_id=campaign_id)["id"])
    if g1.status != "APPROVED":
        return stage("G1_REVIEW", "WAITING_HUMAN" if g1.status == "PENDING" else "BLOCKED", g1=g1.status, awaiting="G1 approval")

    collection = s.get(StudioArtifact, json.loads(selection.content_json)["treatment_collection_ref"]["artifact_id"])
    refs = [_ref(selection, approval_request_id=g1.id), _ref(collection), _ref(_out(s, decision, "CreativeDecisionPack")), _ref(ledger, approval_request_id=_approved(s, "PRODUCT_FACT", ledger)),
            _ref(claims, approval_request_id=_approved(s, "CLAIM", claims)), _ref(_out(s, a1, "ProductStateDictionary")), _ref(_out(s, a2, "AudienceBible"))]
    director = mk("A0", "DIRECTOR_PACKAGE", "director_package", refs=refs)
    if not _ok(director):
        return stage("DIRECTOR_PACKAGE")

    plan_art = _out(s, director, "AssetWorkOrderPlan")
    plan = json.loads(plan_art.content_json)
    errors = validate_plan(s, campaign, plan)
    if errors:
        return stage("PLAN_REJECTED", "BLOCKED", plan_errors=errors, plan_artifact_id=plan_art.id)
    package = _out(s, director, "DirectorPackage")
    created: dict[str, Any] = {}
    for item in plan["items"]:
        wo = asset_svc.create_work_order(s, p, campaign_id=campaign_id, asset_type=item["asset_type"], operation=item["operation"],
                                         requirements={**item["requirements"], "item_id": item["item_id"]}, asset_id=item.get("asset_id"),
                                         idempotency_key=f"{campaign_id}:wo:{item['item_id']}")
        if wo["status"] == "REQUESTED":
            wo = asset_svc.reuse_check(s, p, wo["id"])
        created[item["item_id"]] = wo
    tasks: dict[str, StudioAgentTask] = {}
    for item in plan["items"]:
        wo = created[item["item_id"]]
        if wo["reuse_result"] == "REUSE_FULL":
            continue
        agent = item["agent_id"]
        deps = [(director.id, None)]
        if agent == "A6":
            deps.append((a1.id, None))
        deps += [(tasks[x].id, None) for x in item["depends_on"] if x in tasks]
        tasks[item["item_id"]] = mk(agent, TASK_FOR_AGENT[agent], f"asset:{item['item_id']}", deps,
                                    params={"work_order_id": wo["id"], "item_id": item["item_id"], "missing_panels": [x["panel_code"] for x in wo["panels"] if x["status"] == "MISSING"]},
                                    stage="ASSET_PRODUCTION")
    state["work_orders"] = {k: v["id"] for k, v in created.items()}
    state["plan_artifact_id"], state["package_artifact_id"] = plan_art.id, package.id
    state["reused_items"] = [k for k, v in created.items() if v["reuse_result"] == "REUSE_FULL"]
    if not all(_ok(t) for t in tasks.values()):
        return stage("ASSET_PRODUCTION", **state)
    if not state.get("shots_requested"):
        audit(s, p, "campaign.assets_planned", "campaign", campaign_id, {"tasks": len(tasks)})
        return stage("ASSET_PRODUCTION_DONE", "COMPLETED", **state)

    # m3: shots are planned only from the exact locked asset versions pinned when the editor requested them.
    scripts = _out(s, a3, "ScriptCollection")
    asset_params = {"available_assets": state["shot_assets"], "selected_treatment_id": json.loads(selection.content_json)["treatment_id"],
                    "shot_profile": prof.SHOT_PROFILE, "aspect": prof.ASPECT}
    deps = [(director.id, None)] + [(x.id, None) for x in tasks.values()]
    a7 = mk("A7", "ACTION", "action", deps, refs=[_ref(package), _ref(scripts), _ref(_out(s, a1, "ProductStateDictionary"))], params=asset_params, stage="SHOT_PLANNING")
    if not _ok(a7):
        return stage("SHOT_PLANNING", **state)
    blueprint = _out(s, a7, "ActionBlueprint")
    a8 = mk("A8", "STORYBOARD", "storyboard", [(a7.id, None)], refs=[_ref(package), _ref(scripts), _ref(blueprint), _ref(_out(s, a1, "ProductStateDictionary")),
                                                                      _ref(claims, approval_request_id=_approved(s, "CLAIM", claims))], params=asset_params, stage="SHOT_PLANNING")
    if not _ok(a8):
        return stage("SHOT_PLANNING", **state)
    shot_errors = shots_svc.materialize(s, p, campaign_id, script_artifact=scripts, selected_treatment_id=asset_params["selected_treatment_id"],
                                        storyboard=_out(s, a8, "Storyboard"), package_set=_out(s, a8, "ShotPackageSet"), blueprint=blueprint)
    if shot_errors:
        return stage("SHOT_PLAN_REJECTED", "BLOCKED", shot_errors=shot_errors, **state)
    audit(s, p, "campaign.shots_planned", "campaign", campaign_id, {})
    return stage("SHOTS_READY", "COMPLETED", **state)


def request_shots(s: Session, p: Principal, campaign_id: str) -> dict[str, Any]:
    """Editor trigger: pins the locked, rights-cleared asset versions the shot agents may reference."""

    p.require("write")
    campaign = get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    flow = _flow(s, campaign)
    state = json.loads(flow.state_json)
    if flow.stage not in ("ASSET_PRODUCTION_DONE", "SHOT_PLANNING", "SHOT_PLAN_REJECTED", "SHOTS_READY") or "plan_artifact_id" not in state:
        raise StudioError("ASSETS_NOT_PLANNED", "Asset production must finish before shots can be planned.", 409, stage=flow.stage)
    if state.get("shots_requested"):
        return {"stage": flow.stage, "shot_assets": state["shot_assets"]}
    assets = shots_svc.collect_locked_assets(s, p.workspace_id)
    missing = shots_svc.missing_asset_types(assets)
    if missing:
        raise StudioError("ASSETS_NOT_LOCKED", "Locked, rights-cleared asset versions are required before shot planning.", 409, missing=missing)
    state.update(shots_requested=True, shot_assets=assets)
    flow.state_json, flow.status, flow.updated_at = d.canonical_json(state), "RUNNING", d.now_iso()
    audit(s, p, "campaign.shots_requested", "campaign", campaign_id, {"assets": len(assets)})
    s.flush()
    return {"stage": flow.stage, "shot_assets": assets}


def _approved(s: Session, gate: str, art: StudioArtifact) -> str:
    return s.scalar(select(StudioApprovalRequest.id).where(StudioApprovalRequest.gate_code == gate, StudioApprovalRequest.artifact_version_id == art.id,
                                                           StudioApprovalRequest.status == "APPROVED"))


def submit_treatment_selection(s: Session, p: Principal, campaign_id: str, *, treatment_id: str) -> dict[str, Any]:
    """A human (editor) picks 1 of 3. The selection is an artifact authored by that human, so G1 needs someone else."""

    p.require("write")
    if p.role == "SYSTEM":
        raise StudioError("SELECTION_NEEDS_HUMAN", "Treatment selection must be made by a person.", 403)
    campaign = get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    flow = _flow(s, campaign)
    if json.loads(flow.state_json).get("rp1") != {"PRODUCT_FACT": "APPROVED", "CLAIM": "APPROVED"}:
        raise StudioError("RP1_NOT_APPROVED", "Product facts and claims must be approved (RP-1) before selection.", 409)
    a3 = _task(s, campaign_id, f"{campaign_id}:treatments")
    decision = _task(s, campaign_id, f"{campaign_id}:creative_decision")
    if not (_ok(a3) and _ok(decision)):
        raise StudioError("TREATMENTS_NOT_READY", "Treatments and decision pack are not ready.", 409)
    collection, pack = _out(s, a3, "TreatmentCollection"), _out(s, decision, "CreativeDecisionPack")
    if treatment_id not in {t["treatment_id"] for t in json.loads(collection.content_json)["treatments"]}:
        raise StudioError("UNKNOWN_TREATMENT", "treatment_id is not one of the three treatments.", 422)
    content = {"treatment_id": treatment_id, "treatment_collection_ref": {"artifact_id": collection.id, "content_hash": collection.content_hash},
               "decision_pack_ref": {"artifact_id": pack.id, "content_hash": pack.content_hash}}
    refs = [{"artifact_id": collection.id, "content_hash": collection.content_hash}, {"artifact_id": pack.id, "content_hash": pack.content_hash}]
    now = d.now_iso()
    row = StudioArtifact(id=d.new_id(), workspace_id=p.workspace_id, campaign_id=campaign_id, artifact_type="TreatmentSelection", schema_version=rt.SCHEMA_VERSION,
                         content_json=d.canonical_json(content), input_refs_json=d.canonical_json(refs),
                         content_hash=rt.artifact_hash("TreatmentSelection", rt.SCHEMA_VERSION, content, refs), created_by=p.user_id, created_at=now, updated_at=now)
    s.add(row)
    s.flush()
    audit(s, p, "campaign.treatment_selected", "artifact", row.id, {"treatment_id": treatment_id})
    request = approvals.request_approval(s, service_principal(s, p.workspace_id), gate_code="G1", artifact_type="AGENT_ARTIFACT",
                                         artifact_version_id=row.id, campaign_id=campaign_id)
    return {"artifact": rt.artifact_dict(row, with_content=False), "g1_approval_request": request}
