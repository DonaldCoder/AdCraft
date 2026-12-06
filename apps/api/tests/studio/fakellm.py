"""CONTRACT-TEST double of an OpenAI-compatible endpoint. It is NOT evidence about any real model or provider."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx

FACT_OK = {"fact_id": "f1", "statement": "Net weight 50g", "status": "CONFIRMED_BY_SOURCE", "evidence": [{"source": "spec.txt"}]}


def sample(kind: str, ctx: dict[str, Any]) -> dict[str, Any]:
    t = lambda i: {"treatment_id": f"t{i}", "title": f"T{i}", "logline": "l", "beats": ["b"], "claims_used": [], "asset_gaps": [], "feasibility": "ok"}
    dims = {k: 5 for k in ["audience_relevance", "product_expression", "claim_risk", "asset_gap", "shot_generatability", "cost", "complexity"]}
    plan_items = ctx.get("plan_items") or [
        {"item_id": "i1", "asset_type": "PERSONA_MASTER", "agent_id": "A4", "operation": "CREATE", "requirements": {}, "depends_on": [], "acceptance": ["front"], "estimated_cost_fen": 3000},
        {"item_id": "i2", "asset_type": "BACKGROUND", "agent_id": "A5", "operation": "CREATE", "requirements": {}, "depends_on": [], "acceptance": ["wide"], "estimated_cost_fen": 3000},
        {"item_id": "i3", "asset_type": "PRODUCT_VISUAL", "agent_id": "A6", "operation": "CREATE", "requirements": {}, "depends_on": [], "acceptance": ["label"], "estimated_cost_fen": 4000},
    ]
    obj = {"type": "object"}
    table = {
        "BriefAnalysis": {"goal": "launch", "constraints": [], "missing_fields": [], "conflicts": [], "assumptions": []},
        "ProductIntelligence": {"product_name": "Cream", "category": "skincare", "packaging": {}, "sources": ["s"], "unknowns": ["shelf life"]},
        "FactLedger": {"facts": [FACT_OK, {"fact_id": "f2", "statement": "Shelf life", "status": "UNKNOWN"}]},
        "ClaimRegister": {"claims": [{"claim_id": "c1", "text": "Hydrates", "status": "PROPOSED", "fact_ids": ["f1"]}]},
        "ProductStateDictionary": {"states": [{"state": "closed"}]},
        "AudienceBible": {"segments": [{"name": "urban"}], "motivations": ["m"], "pain_points": ["p"]},
        "InsightEvidence": {"insights": [{"insight": "i", "evidence": [{"source": "s"}], "confidence": "LOW"}]},
        "ResearchEvaluation": {"evidence_gaps": [], "conflicts": [], "unknowns_kept_unknown": ["shelf life"], "constraints_for_creative": []},
        "TreatmentCollection": {"treatments": [t(1), t(2), t(3)]},
        "ScriptCollection": {"scripts": [{"treatment_id": "t1"}]},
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
    }
    return table[kind]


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
