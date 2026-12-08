"""A0-A9 Agent definitions, seeding and Campaign binding (design §5.4.1, architecture §8.1)."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.agents.schemas import ARTIFACT_SCHEMAS, ENVELOPE_SCHEMA, SCHEMA_VERSION
from app.studio.core import Principal
from app.studio.errors import StudioError
from app.studio.models import StudioAgentBinding, StudioAgentDefinition, StudioCampaign

DEFINITION_VERSION = "1.0.0"
COMMON_RULES = (
    "You are a specialist inside an advertising production pipeline. Reply with ONE JSON object: "
    '{"artifacts":[{"artifact_type":...,"schema_version":"1.0.0","content":{...}}],"prompt_jobs":[],"blocking_questions":[],"warnings":[]}. '
    "Use only the information in the supplied ContextPack. Never invent facts: anything unsupported is UNKNOWN. "
    "You cannot call other agents, approve, lock, spend money or submit media; you only return artifacts."
)

# agent -> (name, activation, {task_type: [artifact types]}, role prompt)
AGENTS: dict[str, tuple[str, str, dict[str, list[str]], str]] = {
    "A0": ("Director / Executive Producer", "ALWAYS_AVAILABLE", {
        "BRIEF_ANALYSIS": ["BriefAnalysis"],
        "RESEARCH_EVALUATION": ["ResearchEvaluation"],
        "CREATIVE_DECISION": ["CreativeDecisionPack"],
        "DIRECTOR_PACKAGE": ["DirectorPackage", "AssetWorkOrderPlan"],
    }, "Analyse the brief, judge research evidence (never promote UNKNOWN to fact), compare the three treatments on audience relevance, "
       "product expression, claim risk, asset gap, shot generatability, cost and complexity, then plan assets after human approval."),
    "A1": ("Product Intelligence", "WORKFLOW_TRIGGERED", {
        "PRODUCT_TRUTH": ["ProductIntelligence", "FactLedger", "ClaimRegister", "ProductStateDictionary"]},
     "Extract product facts with evidence; claims stay PROPOSED until a human confirms them."),
    "A2": ("Audience Research", "WORKFLOW_TRIGGERED", {"AUDIENCE": ["AudienceBible", "InsightEvidence"]},
           "Describe audience segments, motivations and pain points with evidence and confidence."),
    "A3": ("Creative Strategy & Scriptwriter", "WORKFLOW_TRIGGERED", {
        "TREATMENTS": ["TreatmentCollection", "ScriptCollection", "CreativeShotList"]},
     "Write exactly three distinct treatments plus scripts, using only confirmed facts and allowed claims."),
    "A4": ("Character & Casting", "ON_DEMAND", {"PERSONA": ["PersonaDesign", "CharacterSheetPlan"]},
           "Design the persona and its multi-view sheet; respect portrait-rights constraints."),
    "A5": ("Scene & Production Design", "ON_DEMAND", {"SCENE": ["BackgroundDesign", "AnchorMapPlan", "LightingPlan"]},
           "Design the location, anchor map and lighting."),
    "A6": ("Product Visual Director", "WORKFLOW_TRIGGERED", {
        "PRODUCT_VISUAL": ["ProductVisualPlan", "PackagingViews", "MaterialStateAtlasPlan", "LabelManifest"]},
     "Plan packaging views and three independent material states; labels come only from L0 files."),
    "A7": ("Action & Performance Director", "ON_DEMAND", {"ACTION": ["ActionBlueprint", "MotionReferencePlan"]},
           "Plan actions and product interaction from locked assets."),
    "A8": ("Cinematography & Storyboard", "WORKFLOW_TRIGGERED", {
        "STORYBOARD": ["Storyboard", "ShotReferenceMap", "ShotPackageSet"]},
     "Produce the storyboard, shot reference map and shot packages from locked assets."),
    "A9": ("Continuity & Quality Supervisor", "QUALITY_GATE", {
        "QA": ["QAReport", "ContinuityReport", "ReworkPlan"]},
     "Judge continuity and quality against the supplied evidence."),
}
DEFAULT_LIMITS = {"max_tokens": 4096, "timeout_s": 120, "max_attempts": 3, "max_repairs": 1}
ASSET_AGENT = {"PERSONA_MASTER": "A4", "CHARACTER_SHEET": "A4", "EXTRA_ANGLE": "A4", "BACKGROUND": "A5",
               "POPULATED_SCENE": "A5", "ANCHOR_MAP": "A5", "PRODUCT_VISUAL": "A6"}


def _definition_row(agent_id: str) -> dict[str, Any]:
    name, activation, task_types, role = AGENTS[agent_id]
    produces = sorted({t for v in task_types.values() for t in v})
    output_schema = {"envelope": ENVELOPE_SCHEMA, "artifacts": {t: ARTIFACT_SCHEMAS[t] for t in produces}, "task_types": task_types}
    prompt = f"{COMMON_RULES}\nRole {agent_id} {name}: {role}"
    core = {"agent_id": agent_id, "version": DEFINITION_VERSION, "prompt": prompt, "output_schema": output_schema, "produces": produces}
    return {
        "agent_id": agent_id, "version": DEFINITION_VERSION, "name": name, "activation": activation,
        "prompt_text": prompt, "prompt_hash": d.hash_json(prompt),
        "input_schema_json": d.canonical_json({"type": "object", "required": ["task_id", "campaign_id"]}),
        "output_schema_json": d.canonical_json(output_schema), "produces_json": d.canonical_json(produces),
        "tools_json": d.canonical_json(["context.read"]),
        "permissions_json": d.canonical_json({"write": False, "approve": False, "lock": False, "spend": False, "call_agents": False}),
        "limits_json": d.canonical_json(DEFAULT_LIMITS), "definition_hash": d.hash_json(core),
    }


def seed_definitions(s: Session) -> None:
    """Idempotently register the built-in versions; existing rows are never rewritten."""

    now = d.now_iso()
    for agent_id in AGENTS:
        if s.scalar(select(StudioAgentDefinition).where(StudioAgentDefinition.agent_id == agent_id, StudioAgentDefinition.version == DEFINITION_VERSION)):
            continue
        s.add(StudioAgentDefinition(id=d.new_id(), status="ACTIVE", eval_set_version="none", created_at=now, updated_at=now, **_definition_row(agent_id)))
    s.flush()


def definition_dict(row: StudioAgentDefinition) -> dict[str, Any]:
    return {"agent_id": row.agent_id, "version": row.version, "name": row.name, "status": row.status, "activation": row.activation,
            "prompt_hash": row.prompt_hash, "produces": json.loads(row.produces_json), "tools": json.loads(row.tools_json),
            "permissions": json.loads(row.permissions_json), "limits": json.loads(row.limits_json),
            "task_types": json.loads(row.output_schema_json)["task_types"], "definition_hash": row.definition_hash}


def list_definitions(s: Session, p: Principal) -> list[dict[str, Any]]:
    p.require("read")
    seed_definitions(s)
    return [definition_dict(r) for r in s.scalars(select(StudioAgentDefinition).order_by(StudioAgentDefinition.agent_id, StudioAgentDefinition.version))]


def ensure_bindings(s: Session, campaign: StudioCampaign) -> dict[str, StudioAgentBinding]:
    """Pin the ACTIVE definition version of each agent to the Campaign, once. Later definition changes never apply."""

    seed_definitions(s)
    existing = {b.agent_id: b for b in s.scalars(select(StudioAgentBinding).where(StudioAgentBinding.campaign_id == campaign.id))}
    now = d.now_iso()
    for agent_id in AGENTS:
        if agent_id in existing:
            continue
        definition = s.scalars(select(StudioAgentDefinition).where(
            StudioAgentDefinition.agent_id == agent_id, StudioAgentDefinition.status == "ACTIVE")
            .order_by(StudioAgentDefinition.created_at.desc())).first()
        if definition is None:
            raise StudioError("AGENT_NOT_ACTIVE", f"No ACTIVE definition for {agent_id}.", 409)
        row = StudioAgentBinding(id=d.new_id(), workspace_id=campaign.workspace_id, campaign_id=campaign.id, agent_id=agent_id,
                                 agent_version=definition.version, definition_hash=definition.definition_hash, enabled=1,
                                 created_at=now, updated_at=now)
        s.add(row)
        existing[agent_id] = row
    s.flush()
    return existing


def bound_definition(s: Session, campaign: StudioCampaign, agent_id: str) -> StudioAgentDefinition:
    binding = ensure_bindings(s, campaign).get(agent_id)
    if binding is None or not binding.enabled:
        raise StudioError("AGENT_DISABLED", f"{agent_id} is not enabled for this Campaign.", 409)
    definition = s.scalar(select(StudioAgentDefinition).where(StudioAgentDefinition.agent_id == agent_id, StudioAgentDefinition.version == binding.agent_version))
    if definition is None or definition.definition_hash != binding.definition_hash or definition.status in ("DISABLED",):
        raise StudioError("AGENT_DEFINITION_UNAVAILABLE", "Bound definition is missing, changed or disabled.", 409)
    return definition


def list_bindings(s: Session, p: Principal, campaign: StudioCampaign) -> list[dict[str, Any]]:
    p.require("read")
    return [{"agent_id": b.agent_id, "agent_version": b.agent_version, "definition_hash": b.definition_hash, "enabled": bool(b.enabled)}
            for b in sorted(ensure_bindings(s, campaign).values(), key=lambda b: b.agent_id)]


__all__ = ["AGENTS", "ASSET_AGENT", "SCHEMA_VERSION", "bound_definition", "ensure_bindings", "list_bindings", "list_definitions", "seed_definitions"]
