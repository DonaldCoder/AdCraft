"""End-to-end tests for Section 5 (5.1-5.7) Asset Production Subsystem."""

from __future__ import annotations

from tests.studio.conftest import make_png


def _clear_and_lock(studio, version_id: str, content_hash: str) -> None:
    studio.call(
        "PUT",
        f"/assets/versions/{version_id}/rights",
        "OWNER",
        200,
        json={
            "status": "CLEARED",
            "owner": "Brand",
            "license_type": "OWNED",
            "allowed_use": ["PAID_SOCIAL"],
            "territory": ["CN"],
            "evidence_uri": "https://brand.example/rights/1",
        },
    )
    req = studio.call(
        "POST",
        "/approvals",
        "EDITOR",
        201,
        json={"gate_code": "ASSET_LOCK", "artifact_type": "ASSET_VERSION", "artifact_version_id": version_id, "lock_on_approval": True},
    ).json()
    studio.call(
        "POST",
        f"/approvals/{req['id']}/decisions",
        "REVIEWER",
        201,
        json={"decision": "APPROVED", "artifact_version_id": version_id, "content_hash": content_hash},
    )


def test_51_work_order_first_class_fields_and_depends_on(studio):
    cid = studio.campaign()
    pm_id, pm_v1 = studio.asset_version("PERSONA_MASTER", "FRONT", 11, campaign_id=cid)
    wo1 = studio.call(
        "POST",
        "/assets/work-orders",
        "EDITOR",
        201,
        json={
            "campaign_id": cid,
            "asset_type": "PERSONA_MASTER",
            "operation": "CREATE_OR_COMPLETE",
            "required_panels": ["FRONT"],
            "reuse_policy": "RULES",
            "prompt_review_policy": "AUTO_REVIEW",
            "generation_profile_id": "prof-persona-v1",
            "acceptance_policy_id": "acc-persona-v1",
            "budget_reservation": {"max_fen": 5000, "currency": "CNY"},
        },
    ).json()
    assert wo1["status"] == "REQUESTED"
    assert wo1["specialist_agent"] == "A4"
    assert wo1["prompt_review_policy"] == "AUTO_REVIEW"
    assert wo1["budget_reservation"] == {"max_fen": 5000, "currency": "CNY"}

    wo2 = studio.call(
        "POST",
        "/assets/work-orders",
        "EDITOR",
        201,
        json={
            "campaign_id": cid,
            "asset_type": "CHARACTER_SHEET",
            "operation": "REGENERATE_SELECTED_PANELS",
            "required_panels": ["CLOSE-FRONT", "HAND", "FOREARM", "OUTFIT"],
            "input_refs": [{"asset_id": pm_id, "version_id": pm_v1}],
            "depends_on": [wo1["id"]],
        },
    ).json()
    assert wo2["depends_on"] == [wo1["id"]]
    assert wo2["input_refs"][0]["version_id"] == pm_v1
    assert wo2["required_panels"] == ["CLOSE-FRONT", "FOREARM", "HAND", "OUTFIT"]


def test_53_persona_pipeline_poc_coverage_and_validation(studio):
    cid = studio.campaign()
    wo = studio.call(
        "POST",
        "/assets/work-orders",
        "EDITOR",
        201,
        json={
            "campaign_id": cid,
            "asset_type": "CHARACTER_SHEET",
            "operation": "CREATE",
            "required_panels": ["CLOSE-FRONT", "HAND"],
            "requirements": {
                "name": "Hero Persona",
                "semantic_role": "HERO_HOST",
                "attributes": {
                    "immutable_traits": {"face": "oval", "age_range": "28-32"},
                    "mutable_traits": {"outfit": "white lab coat"},
                    "poc_shots": ["SH-001", "SH-006"],
                    "portrait_rights_confirmed": True,
                },
            },
        },
    ).json()
    studio.call("POST", f"/assets/work-orders/{wo['id']}/reuse-check", "EDITOR", 200)
    ups = {
        code: studio.upload(make_png(seed=200 + i), {"attach_only": True, "panel_code": code})["id"]
        for i, code in enumerate(["CLOSE-FRONT", "HAND"])
    }
    done = studio.call("POST", f"/assets/work-orders/{wo['id']}/fulfill", "EDITOR", 200, json={"upload_ids": ups}).json()
    ver = done["output_version"]
    assert ver["status"] == "READY_FOR_APPROVAL"
    assert ver["validation_status"] == "PASSED"
    assert ver["quality_score"] is not None

    # Requiring full POC coverage flags missing FOREARM
    val = studio.call(
        "POST",
        f"/assets/versions/{ver['id']}/validate",
        "EDITOR",
        200,
        json={"require_poc_coverage": True},
    ).json()
    assert val["passed"] is False
    assert any(issue["code"] == "PERSONA_POC_COVERAGE_MISSING" for issue in val["issues"])


def test_54_background_empty_populated_separation_and_anchor_map(studio):
    cid = studio.campaign()
    # Rejects putting POPULATED scene_occupancy on BACKGROUND asset_type
    png = make_png(seed=300)
    up_init = studio.call(
        "POST",
        "/uploads/init",
        "EDITOR",
        201,
        json={
            "filename": "bg.png",
            "mime": "image/png",
            "size": len(png),
            "campaign_id": cid,
            "purpose": {"asset_type": "BACKGROUND", "name": "Bad BG", "scene_occupancy": "POPULATED"},
        },
    ).json()
    studio.client.put(up_init["upload_url"], content=png)
    res = studio.call("POST", f"/uploads/{up_init['upload_id']}/complete", "EDITOR")
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "EMPTY_BACKGROUND_CANNOT_BE_POPULATED"

    # POPULATED_SCENE is allowed as its own asset_type
    pop_id, pop_v1 = studio.asset_version("POPULATED_SCENE", "WIDE", 305, campaign_id=cid)
    pop_asset = studio.call("GET", f"/assets/{pop_id}", expect=200).json()
    assert pop_asset["scene_occupancy"] == "POPULATED"
    assert pop_v1

    # AnchorMap validation checks required keys
    am_id, am_v1 = studio.asset_version("ANCHOR_MAP", "MAP", 306, campaign_id=cid)
    am_val = studio.call("POST", f"/assets/versions/{am_v1}/validate", "EDITOR", 200, json={}).json()
    assert am_val["passed"] is True  # basic version without anchor_map passes; explicit anchor_map with missing keys fails


def test_55_product_ocr_artwork_manifest_and_action_validator(studio):
    cid = studio.campaign()
    # 1. Product upload OCR + source fact grading
    png = make_png(seed=401)
    up = studio.upload(png, {"attach_only": True, "panel_code": "FRONT"})
    parsed = studio.call(
        "POST",
        f"/uploads/{up['id']}/parse-product",
        "EDITOR",
        200,
        json={
            "source_type": "L0_ARTWORK",
            "declared_facts": [{"field": "net_weight", "value": "50ml"}, {"field": "sku", "value": "CRM-50"}],
        },
    ).json()
    assert parsed["default_grade"] == "L0_OFFICIAL"
    assert parsed["facts"][0]["grade"] == "L0_OFFICIAL"

    # 2. Artwork manifest (L0 only)
    prod_id, prod_v1 = studio.asset_version("PRODUCT_VISUAL", "FRONT", 402, campaign_id=cid)
    bad_art = studio.call(
        "PUT",
        f"/assets/versions/{prod_v1}/artwork-manifest",
        "EDITOR",
        json={"label_source": "GENERATED", "key_texts": ["Fake"], "source_fact_grade": "L0_OFFICIAL"},
    )
    assert bad_art.status_code == 422
    assert bad_art.json()["error"]["code"] == "LABEL_MUST_BE_DETERMINISTIC_L0"

    good_art = studio.call(
        "PUT",
        f"/assets/versions/{prod_v1}/artwork-manifest",
        "EDITOR",
        200,
        json={"label_source": "L0", "key_texts": ["50ml", "Repair Cream"], "barcodes": ["6901234567892"], "regions": [{"box": [0, 0, 10, 10]}]},
    ).json()
    assert good_art["label_source"] == "L0"
    ver_full = studio.call("GET", f"/assets/{prod_id}/versions/{prod_v1}", expect=200).json()
    assert ver_full["artwork_manifest"]["key_texts"] == ["50ml", "Repair Cream"]

    # 3. Action Validator (rejects unauthorized state transition)
    bible = {
        "sku": "CRM-50",
        "states": [
            {"state_id": "SEALED", "transitions": [{"action_id": "UNCAP", "to": "OPEN"}]},
            {"state_id": "OPEN", "transitions": [{"action_id": "SQUEEZE", "to": "EXTRUDED"}]},
        ],
        "physical_constraints": {"no_deform_bottle": True},
    }
    ok_act = studio.call(
        "POST",
        "/product-actions/validate",
        "EDITOR",
        200,
        json={"product_bible": bible, "action_id": "UNCAP", "state_from": "SEALED", "state_to": "OPEN"},
    ).json()
    assert ok_act["valid"] is True

    bad_act = studio.call(
        "POST",
        "/product-actions/validate",
        "EDITOR",
        200,
        json={"product_bible": bible, "action_id": "TELEPORT", "state_from": "SEALED", "state_to": "EXTRUDED", "physical_params": {"bottle_deformed": True}},
    ).json()
    assert bad_act["valid"] is False
    assert any(e["code"] == "UNAUTHORIZED_STATE_TRANSITION" for e in bad_act["errors"])
    assert any(e["code"] == "PHYSICAL_CONSTRAINT_VIOLATION" for e in bad_act["errors"])


def test_56_prompt_runtime_compile_and_policy_guardrails(studio):
    cid = studio.campaign()
    pm_id, pm_v1 = studio.asset_version("PERSONA_MASTER", "FRONT", 501, campaign_id=cid)
    pm_ver = studio.call("GET", f"/assets/{pm_id}/versions/{pm_v1}", expect=200).json()
    _clear_and_lock(studio, pm_v1, pm_ver["content_hash"])

    bible = studio.call(
        "POST",
        "/bibles",
        "EDITOR",
        201,
        json={"bible_type": "CHARACTER", "key": "mia", "content": {"name": "Mia", "identity_traits": ["warm smile"]}},
    ).json()

    wo = studio.call(
        "POST",
        "/assets/work-orders",
        "EDITOR",
        201,
        json={
            "campaign_id": cid,
            "asset_type": "CHARACTER_SHEET",
            "operation": "CREATE",
            "input_refs": [{"asset_id": pm_id, "version_id": pm_v1}],
            "prompt_review_policy": "POLICY_AUTO_APPROVE",
        },
    ).json()

    # 1. Low-risk compile with POLICY_AUTO_APPROVE auto-approves
    compiled = studio.call(
        "POST",
        f"/assets/work-orders/{wo['id']}/compile-prompt",
        "EDITOR",
        201,
        json={
            "template_id": "persona-sheet",
            "template_version": 1,
            "template": "Generate {asset_type} for {subject} with lighting {lighting}",
            "bible_version_ids": [bible["id"]],
            "extra_variables": {"subject": "Mia", "lighting": "soft studio"},
            "required_fields": ["subject", "lighting"],
            "forbidden_terms": ["watermark"],
            "risk_level": "LOW",
        },
    ).json()
    assert compiled["context_hash"]
    assert compiled["body_storage_key"].startswith("workspaces/")
    assert compiled["review_status"] == "APPROVED"
    assert compiled["policy_decision"]["auto_approved"] is True

    # 2. Touching protected domain (CLAIM / PRODUCT_FACT / RIGHTS / G4) forces human review even under POLICY_AUTO_APPROVE
    compiled_protected = studio.call(
        "POST",
        f"/assets/work-orders/{wo['id']}/compile-prompt",
        "EDITOR",
        201,
        json={
            "template_id": "persona-sheet-claim",
            "template_version": 1,
            "template": "Generate {asset_type} for {subject} showing SPF50+",
            "bible_version_ids": [bible["id"]],
            "extra_variables": {"subject": "Mia"},
            "risk_level": "LOW",
            "protected_domains_touched": ["PRODUCT_FACT"],
        },
    ).json()
    assert compiled_protected["review_status"] == "PENDING"
    assert compiled_protected["policy_decision"]["auto_approved"] is False
    assert "protected domains" in compiled_protected["policy_decision"]["reason"].lower()

    # 3. Forbidden term blocks compilation (422)
    blocked = studio.call(
        "POST",
        f"/assets/work-orders/{wo['id']}/compile-prompt",
        "EDITOR",
        json={
            "template_id": "bad",
            "template_version": 1,
            "template": "Generate image with watermark",
            "forbidden_terms": ["watermark"],
        },
    )
    assert blocked.status_code == 422
    assert blocked.json()["error"]["code"] == "PROMPT_FORBIDDEN_CONTENT"


def test_57_reuse_engine_9d_scoring_and_ask_user(studio):
    cid = studio.campaign()
    # Create two distinct locked BACKGROUND assets with WIDE panel -> reuse_check without asset_id triggers ASK_USER
    bg1, v1 = studio.asset_version("BACKGROUND", "WIDE", 601, campaign_id=cid, compat={"location": "lab"})
    v1_info = studio.call("GET", f"/assets/{bg1}/versions/{v1}", expect=200).json()
    _clear_and_lock(studio, v1, v1_info["content_hash"])

    bg2, v2 = studio.asset_version("BACKGROUND", "WIDE", 602, campaign_id=cid, compat={"location": "lab"})
    v2_info = studio.call("GET", f"/assets/{bg2}/versions/{v2}", expect=200).json()
    _clear_and_lock(studio, v2, v2_info["content_hash"])

    wo = studio.call(
        "POST",
        "/assets/work-orders",
        "EDITOR",
        201,
        json={
            "campaign_id": cid,
            "asset_type": "BACKGROUND",
            "required_panels": ["WIDE"],
            "requirements": {"compat": {"location": "lab"}},
        },
    ).json()
    chk = studio.call("POST", f"/assets/work-orders/{wo['id']}/reuse-check", "EDITOR", 200).json()
    assert chk["reuse_result"] == "ASK_USER"
    # Verify 9-dimension score breakdown is returned
    cand = chk["reuse_detail"]["candidates"][0]
    assert len(cand["dimensions"]) == 9
    assert 0.0 <= cand["score"] <= 1.0

    # User confirms v1 -> REUSE_FULL and WorkOrder advances to READY_FOR_APPROVAL
    confirmed = studio.call(
        "POST",
        f"/assets/work-orders/{wo['id']}/confirm-reuse",
        "EDITOR",
        200,
        params={"asset_version_id": v1},
    ).json()
    assert confirmed["reuse_result"] == "REUSE_FULL"
    assert confirmed["status"] == "READY_FOR_APPROVAL"
    assert confirmed["chosen_version_id"] == v1
