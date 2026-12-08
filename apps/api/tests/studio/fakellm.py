"""CONTRACT-TEST double of an OpenAI-compatible endpoint. It is NOT evidence about any real model or provider."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx

FACT_OK = {"fact_id": "f1", "statement": "Net weight 50g", "status": "CONFIRMED_BY_SOURCE", "evidence": [{"source": "spec.txt"}]}


def sample(kind: str, ctx: dict[str, Any]) -> dict[str, Any]:
    def t(i: int) -> dict[str, Any]:
        return {"treatment_id": f"t{i}", "title": f"T{i}", "logline": "l", "beats": ["b"], "claims_used": [], "asset_gaps": [], "feasibility": "ok"}

    dims = {k: 5 for k in ["audience_relevance", "product_expression", "claim_risk", "asset_gap", "shot_generatability", "cost", "complexity"]}
    plan_items = ctx.get("plan_items") or [
        {"item_id": "i1", "asset_type": "PERSONA_MASTER", "agent_id": "A4", "operation": "CREATE", "requirements": {}, "depends_on": [], "acceptance": ["front"], "estimated_cost_fen": 3000},
        {"item_id": "i2", "asset_type": "BACKGROUND", "agent_id": "A5", "operation": "CREATE", "requirements": {}, "depends_on": [], "acceptance": ["wide"], "estimated_cost_fen": 3000},
        {"item_id": "i3", "asset_type": "PRODUCT_VISUAL", "agent_id": "A6", "operation": "CREATE", "requirements": {}, "depends_on": [], "acceptance": ["label"], "estimated_cost_fen": 4000},
    ]
    table = {
        "BriefAnalysis": {"goal": "launch", "constraints": [], "missing_fields": [], "conflicts": [], "assumptions": []},
        "ProductIntelligence": {"product_name": "Cream", "category": "skincare", "packaging": {}, "sources": ["s"], "unknowns": ["shelf life"]},
        "FactLedger": {"facts": [FACT_OK, {"fact_id": "f2", "statement": "Shelf life", "status": "UNKNOWN"}]},
        "ClaimRegister": {"claims": [{"claim_id": "c1", "text": "Hydrates", "status": "PROPOSED", "fact_ids": ["f1"]}]},
        "ProductStateDictionary": {"states": [{"state_id": "closed", "transitions": [{"action_id": "open_lid", "to": "open"}]}, {"state_id": "open", "transitions": []}]},
        "AudienceBible": {"segments": [{"name": "urban"}], "motivations": ["m"], "pain_points": ["p"]},
        "InsightEvidence": {"insights": [{"insight": "i", "evidence": [{"source": "s"}], "confidence": "LOW"}]},
        "ResearchEvaluation": {"evidence_gaps": [], "conflicts": [], "unknowns_kept_unknown": ["shelf life"], "constraints_for_creative": []},
        "TreatmentCollection": {"treatments": [t(1), t(2), t(3)]},
        "ScriptCollection": {"scripts": [{"treatment_id": f"t{i}", "scenes": [
            {"scene_code": f"S{n}", "beat": f"beat{n}", "conflict": "c", "stakes": "s", "turn": "t"} for n in (1, 2, 3)]} for i in (1, 2, 3)]},
        "CreativeShotList": {"shots": [{"id": "s1"}]},
        "CreativeDecisionPack": {"scores": [{"treatment_id": f"t{i}", "dimensions": dims} for i in (1, 2, 3)], "recommended_treatment_id": "t1", "rationale": "r", "risks": []},
        "DirectorPackage": {k: {} for k in ["product", "audience", "creative", "script", "persona", "scene", "product_visual", "action", "shot_strategy"]} | {"selected_treatment_id": "t1"},
        "AssetWorkOrderPlan": {"items": plan_items},
        "PersonaDesign": {"persona_name": "Mei", "identity_traits": ["x"], "views": ["front"], "rights_constraints": ["synthetic"]},
        "CharacterSheetPlan": {"panels": ["FRONT"]},
        "BackgroundDesign": {"location": "cafe", "layout": "l", "lighting": "soft", "panels": ["WIDE"]},
        "AnchorMapPlan": {"anchors": [{"id": "a"}]},
        "LightingPlan": {"setups": [{"id": "l"}]},
        "ProductVisualPlan": {"sku": "SKU1", "views": ["front"], "label_policy": "L0 only"},
        "PackagingViews": {"views": [{"v": "front"}]},
        "MaterialStateAtlasPlan": {"states": [{"state_kind": k, "description": "d"} for k in ("EXTRUDED", "SPREAD", "THIN_LAYER")]},
        "LabelManifest": {"label_source": "L0", "regions": []},
        "QAReport": {"findings": [], "verdict": "PASS", "scores": {"product_fidelity": 5, "composition": 4}},
        "ContinuityReport": {"dimensions": []},
        "ReworkPlan": {"targets": []},
    }
    if kind in SHOT_KINDS:
        return shot_sample(kind, ctx)
    return table[kind]


SHOT_KINDS = ("ActionBlueprint", "MotionReferencePlan", "Storyboard", "ShotReferenceMap", "ShotPackageSet")
SHOTS = [("SH-002", "S1", 2.5), ("SH-003", "S1", 2.0), ("SH-004", "S2", 3.5), ("SH-005", "S2", 2.5), ("SH-006", "S3", 2.5), ("SH-008", "S3", 2.0)]


def shot_refs(ctx: dict[str, Any]) -> list[dict[str, str]]:
    """References are taken only from the locked versions pinned in the task params."""

    assets = ctx["params"]["available_assets"]

    def pick(kind: str, panel: str) -> dict[str, Any]:
        return next(a for a in assets if a["asset_type"] == kind and panel in a["panels"])

    return [{"role": "persona", "asset_version_id": pick("PERSONA_MASTER", "FRONT")["asset_version_id"], "panel_code": "FRONT"},
            {"role": "background", "asset_version_id": pick("BACKGROUND", "WIDE")["asset_version_id"], "panel_code": "WIDE"},
            {"role": "label", "asset_version_id": pick("PRODUCT_VISUAL", "LABEL-L0")["asset_version_id"], "panel_code": "LABEL-L0"}]


def shot_sample(kind: str, ctx: dict[str, Any]) -> dict[str, Any]:
    if kind == "ActionBlueprint":
        return {"shots": [{"shot_code": c, "action_id": "open_lid", "product_state_from": "closed", "product_state_to": "open", "description": f"hand opens lid {c}"} for c, _, _ in SHOTS]}
    if kind == "MotionReferencePlan":
        return {"references": []}
    if kind == "Storyboard":
        return {"shots": [{"shot_code": c, "scene_code": sc, "duration_s": dur, "framing": "medium", "description": f"{c} action"} for c, sc, dur in SHOTS]}
    if kind == "ShotReferenceMap":
        return {"shots": [{"shot_code": c, "references": shot_refs(ctx)} for c, _, _ in SHOTS]}
    return {"packages": [{
        "shot_code": c, "duration_s": dur, "aspect": "9:16", "camera": {"move": "static"},
        "action": {"action_id": "open_lid", "product_state_from": "closed", "product_state_to": "open"}, "references": shot_refs(ctx),
        "claims": ["c1"], "subtitle": {"lang": "en-US", "text": "Hydrates"}, "ui_text": {"lang": "zh-CN", "text": "保湿"},
        "audio": {"dialogue": False, "voice_over": False}, "label": {"visible": True, "source": "L0"}} for c, _, dur in SHOTS]}


def envelope(ctx: dict[str, Any], mutate: Callable[[dict[str, Any]], None] | None = None) -> str:
    items = [{"artifact_type": k, "schema_version": "1.0.0", "content": sample(k, ctx)} for k in ctx["expected_artifacts"]]
    body = {"artifacts": items, "prompt_jobs": [], "blocking_questions": [], "warnings": []}
    if mutate:
        mutate(body)
    return json.dumps(body)


class FakeLlm:
    def __init__(self, *, mutate: Callable[[str, int, dict[str, Any]], str | None] | None = None, status: Callable[[int], int] | None = None,
                 plan_items: list | None = None) -> None:
        self.requests: list[dict[str, Any]] = []
        self.mutate, self.status, self.plan_items = mutate, status, plan_items
        self.by_task: dict[str, int] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append({"headers": dict(request.headers), "body": body, "url": str(request.url)})
        n = len(self.requests)
        if self.status and self.status(n) != 200:
            return httpx.Response(self.status(n), json={"error": "x"}, headers={"Retry-After": "1"})
        ctx = json.loads(body["messages"][1]["content"])
        if self.plan_items:
            ctx["plan_items"] = self.plan_items
        call_no = self.by_task[ctx["task_id"]] = self.by_task.get(ctx["task_id"], 0) + 1
        text = None
        if self.mutate:
            text = self.mutate(ctx["task_type"], call_no, ctx)
        if text is None:
            text = envelope(ctx)
        return httpx.Response(200, json={"model": body["model"], "choices": [{"message": {"content": text}}],
                                         "usage": {"prompt_tokens": 1000, "completion_tokens": 500}})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)
