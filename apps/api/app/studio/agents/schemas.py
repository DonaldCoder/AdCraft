"""JSON Schemas for every Agent artifact (AI_AD_STUDIO design §21.3/21.4). Schema errors are CONTRACT_ERRORs."""

from __future__ import annotations

from typing import Any

SCHEMA_VERSION = "1.0.0"

_s = {"type": "string", "minLength": 1}
_sl = {"type": "array", "items": _s}
_ref = {
    "type": "object",
    "required": ["artifact_id", "content_hash"],
    "properties": {"artifact_id": _s, "content_hash": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"}},
}


def _obj(required: list[str], props: dict[str, Any], extra: bool = True) -> dict[str, Any]:
    return {"type": "object", "required": required, "properties": props, "additionalProperties": extra}


_EVIDENCE_RULE = {
    "if": {"properties": {"status": {"enum": ["CONFIRMED_BY_SOURCE", "CONFLICT"]}}, "required": ["status"]},
    "then": {"required": ["evidence"], "properties": {"evidence": {"type": "array", "minItems": 1}}},
}

_TREATMENT = _obj(
    ["treatment_id", "title", "logline", "beats", "claims_used", "asset_gaps", "feasibility"],
    {"treatment_id": _s, "title": _s, "logline": _s, "beats": {"type": "array", "minItems": 1, "items": _s},
     "claims_used": _sl, "asset_gaps": _sl, "feasibility": _s},
)

_PLAN_ITEM = _obj(
    ["item_id", "asset_type", "agent_id", "operation", "requirements", "depends_on", "acceptance", "estimated_cost_fen"],
    {"item_id": _s, "asset_type": _s, "agent_id": {"enum": ["A4", "A5", "A6"]},
     "operation": {"enum": ["CREATE", "UPDATE", "CREATE_OR_COMPLETE", "ADD_PANELS", "REGENERATE_SELECTED_PANELS"]},
     "requirements": {"type": "object"}, "depends_on": _sl, "acceptance": _sl,
     "estimated_cost_fen": {"type": "integer", "minimum": 0}, "asset_id": _s},
)

_DIMENSIONS = ["audience_relevance", "product_expression", "claim_risk", "asset_gap", "shot_generatability", "cost", "complexity"]

ARTIFACT_SCHEMAS: dict[str, dict[str, Any]] = {
    "BriefAnalysis": _obj(["goal", "constraints", "missing_fields", "conflicts", "assumptions"],
                          {"goal": _s, "constraints": _sl, "missing_fields": _sl, "conflicts": _sl, "assumptions": _sl}),
    "ProductIntelligence": _obj(["product_name", "category", "packaging", "sources", "unknowns"],
                                {"product_name": _s, "category": _s, "packaging": {"type": "object"}, "sources": _sl, "unknowns": _sl}),
    "FactLedger": _obj(["facts"], {"facts": {"type": "array", "items": {
        **_obj(["fact_id", "statement", "status"], {"fact_id": _s, "statement": _s,
                                                    "status": {"enum": ["CONFIRMED_BY_SOURCE", "UNKNOWN", "CONFLICT"]},
                                                    "evidence": {"type": "array"}}), **_EVIDENCE_RULE}}}),
    "ClaimRegister": _obj(["claims"], {"claims": {"type": "array", "items": _obj(
        ["claim_id", "text", "status", "fact_ids"],
        {"claim_id": _s, "text": _s, "status": {"enum": ["PROPOSED", "UNKNOWN"]}, "fact_ids": _sl})}}),
    "ProductStateDictionary": _obj(["states"], {"states": {"type": "array", "minItems": 1, "items": _obj(
        ["state_id"], {"state_id": _s, "transitions": {"type": "array", "items": _obj(["action_id", "to"], {"action_id": _s, "to": _s})}})}}),
    "AudienceBible": _obj(["segments", "motivations", "pain_points"], {"segments": {"type": "array", "minItems": 1}, "motivations": _sl, "pain_points": _sl}),
    "InsightEvidence": _obj(["insights"], {"insights": {"type": "array", "items": _obj(
        ["insight", "evidence", "confidence"], {"insight": _s, "evidence": {"type": "array", "minItems": 1},
                                                "confidence": {"enum": ["LOW", "MEDIUM", "HIGH"]}})}}),
    "ResearchEvaluation": _obj(["evidence_gaps", "conflicts", "unknowns_kept_unknown", "constraints_for_creative"],
                               {"evidence_gaps": _sl, "conflicts": _sl, "unknowns_kept_unknown": _sl, "constraints_for_creative": _sl}),
    "TreatmentCollection": _obj(["treatments"], {"treatments": {"type": "array", "minItems": 3, "maxItems": 3, "items": _TREATMENT}}),
    "ScriptCollection": _obj(["scripts"], {"scripts": {"type": "array", "minItems": 1, "items": _obj(
        ["treatment_id", "scenes"], {"treatment_id": _s, "scenes": {"type": "array", "minItems": 1, "items": _obj(
            ["scene_code", "beat", "conflict", "stakes", "turn"], {k: _s for k in ("scene_code", "beat", "conflict", "stakes", "turn")})}})}}),
    "CreativeShotList": _obj(["shots"], {"shots": {"type": "array", "minItems": 1}}),
    "CreativeDecisionPack": _obj(
        ["scores", "recommended_treatment_id", "rationale", "risks"],
        {"scores": {"type": "array", "minItems": 3, "maxItems": 3, "items": _obj(
            ["treatment_id", "dimensions"], {"treatment_id": _s, "dimensions": _obj(
                _DIMENSIONS, {k: {"type": "number", "minimum": 0, "maximum": 10} for k in _DIMENSIONS})})},
         "recommended_treatment_id": _s, "rationale": _s, "risks": _sl}),
    "DirectorPackage": _obj(
        ["selected_treatment_id", "product", "audience", "creative", "script", "persona", "scene", "product_visual", "action", "shot_strategy"],
        {k: {"type": "object"} for k in ["product", "audience", "creative", "script", "persona", "scene", "product_visual", "action", "shot_strategy"]}
        | {"selected_treatment_id": _s}),
    "AssetWorkOrderPlan": _obj(["items"], {"items": {"type": "array", "minItems": 1, "items": _PLAN_ITEM}}),
    "PersonaDesign": _obj(["persona_name", "identity_traits", "views", "rights_constraints"],
                          {"persona_name": _s, "identity_traits": _sl, "views": _sl, "rights_constraints": _sl}),
    "CharacterSheetPlan": _obj(["panels"], {"panels": _sl}),
    "BackgroundDesign": _obj(["location", "layout", "lighting", "panels"], {"location": _s, "layout": _s, "lighting": _s, "panels": _sl}),
    "AnchorMapPlan": _obj(["anchors"], {"anchors": {"type": "array", "minItems": 1}}),
    "LightingPlan": _obj(["setups"], {"setups": {"type": "array", "minItems": 1}}),
    "ProductVisualPlan": _obj(["sku", "views", "label_policy"], {"sku": _s, "views": _sl, "label_policy": _s}),
    "PackagingViews": _obj(["views"], {"views": {"type": "array", "minItems": 1}}),
    "MaterialStateAtlasPlan": _obj(["states"], {"states": {"type": "array", "minItems": 3, "maxItems": 3, "items": _obj(
        ["state_kind", "description"], {"state_kind": {"enum": ["EXTRUDED", "SPREAD", "THIN_LAYER"]}, "description": _s})}}),
    "LabelManifest": _obj(["label_source", "regions"], {"label_source": {"const": "L0"}, "regions": {"type": "array"}}),
    "ActionBlueprint": _obj(["shots"], {"shots": {"type": "array", "minItems": 1, "items": _obj(
        ["shot_code", "action_id", "product_state_from", "product_state_to", "description"],
        {k: _s for k in ("shot_code", "action_id", "product_state_from", "product_state_to", "description")})}}),
    "MotionReferencePlan": _obj(["references"], {"references": {"type": "array"}}),
    "Storyboard": _obj(["shots"], {"shots": {"type": "array", "minItems": 1, "items": _obj(
        ["shot_code", "scene_code", "duration_s", "framing", "description"],
        {"shot_code": _s, "scene_code": _s, "duration_s": {"type": "number", "exclusiveMinimum": 0}, "framing": _s, "description": _s})}}),
    "ShotReferenceMap": _obj(["shots"], {"shots": {"type": "array", "minItems": 1, "items": _obj(
        ["shot_code", "references"], {"shot_code": _s, "references": {"type": "array", "minItems": 1, "items": _obj(
            ["role", "asset_version_id", "panel_code"], {"role": _s, "asset_version_id": _s, "panel_code": _s})}})}}),
    "ShotPackageSet": _obj(["packages"], {"packages": {"type": "array", "minItems": 1, "items": _obj(
        ["shot_code", "duration_s", "aspect", "camera", "action", "references", "claims", "subtitle", "ui_text", "audio", "label"],
        {"shot_code": _s, "duration_s": {"type": "number", "exclusiveMinimum": 0}, "aspect": _s, "camera": {"type": "object"},
         "action": _obj(["action_id", "product_state_from", "product_state_to"], {k: _s for k in ("action_id", "product_state_from", "product_state_to")}),
         "references": {"type": "array", "items": _obj(["role", "asset_version_id", "panel_code"], {k: _s for k in ("role", "asset_version_id", "panel_code")})},
         "claims": _sl, "subtitle": _obj(["lang", "text"], {"lang": _s, "text": _s}), "ui_text": _obj(["lang", "text"], {"lang": _s, "text": _s}),
         "audio": _obj(["dialogue", "voice_over"], {"dialogue": {"type": "boolean"}, "voice_over": {"type": "boolean"}}),
         "label": _obj(["visible", "source"], {"visible": {"type": "boolean"}, "source": _s})})}}),
    "QAReport": _obj(["findings", "verdict"], {"findings": {"type": "array"}, "verdict": {"enum": ["PASS", "FAIL"]}}),
    "ContinuityReport": _obj(["dimensions"], {"dimensions": {"type": "array"}}),
    "ReworkPlan": _obj(["targets"], {"targets": {"type": "array"}}),
    # Written by a human, never by an agent.
    "TreatmentSelection": _obj(["treatment_id", "treatment_collection_ref", "decision_pack_ref"],
                               {"treatment_id": _s, "treatment_collection_ref": _ref, "decision_pack_ref": _ref}),
}

ENVELOPE_SCHEMA = _obj(
    ["artifacts"],
    {"artifacts": {"type": "array", "minItems": 1, "items": _obj(
        ["artifact_type", "schema_version", "content"],
        {"artifact_type": _s, "schema_version": _s, "content": {"type": "object"}})},
     "prompt_jobs": {"type": "array"}, "blocking_questions": {"type": "array"}, "warnings": {"type": "array"}},
)
