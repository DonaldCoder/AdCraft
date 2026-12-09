"""Phase 1 Pilot Workbench API tests: work order listing, pilot acceptance report, effort & evaluation."""

from __future__ import annotations

from tests.studio.conftest import Studio


def test_pilot_workbench_endpoints(studio: Studio) -> None:
    # 1. Create Body Lotion 15s 6-shot pilot campaign (default CNY 160 cap = 16000 fen)
    camp = studio.call(
        "POST",
        "/campaigns",
        expect=201,
        json={
            "name": "身体乳 15s 竖屏试点广告",
            "brief": {
                "product": "柔润修护身体乳（开盖挤压软管装 200ml）",
                "objective": "验证 15s 9:16 6镜广告端到端闭环",
                "packaging_type": "flip_top_squeeze",
                "aspect": "9:16",
                "duration_sec": 15,
            },
        },
    ).json()
    assert camp["budget_limit_fen"] == 16000
    cid = camp["id"]

    # 2. Create a work order and verify GET /assets/work-orders?campaign_id=...
    studio.call(
        "POST",
        "/assets/work-orders",
        expect=201,
        json={
            "campaign_id": cid,
            "asset_type": "PRODUCT_VISUAL",
            "operation": "CREATE_OR_COMPLETE",
            "required_panels": ["FRONT", "BACK", "CAP_OPEN", "LABEL_L0"],
            "requirements": {"packaging_type": "flip_top_squeeze"},
        },
    )

    wo_list = studio.call("GET", f"/assets/work-orders?campaign_id={cid}", expect=200).json()
    assert len(wo_list) == 1
    assert wo_list[0]["asset_type"] == "PRODUCT_VISUAL"

    # 3. Record manual effort and operator evaluation
    studio.call(
        "POST",
        f"/campaigns/{cid}/pilot-effort",
        expect=201,
        json={"role": "运营", "stage": "Brief与素材准备", "minutes": 45, "note": "核对开盖挤压身体乳包装"},
    )
    studio.call(
        "POST",
        f"/campaigns/{cid}/pilot-evaluation",
        expect=201,
        json={"verdict": "USABLE", "score": 4, "note": "整体可控，包装与成本达标"},
    )

    # 4. Fetch pilot report and verify 8-item checklist & metrics
    data = studio.call("GET", f"/campaigns/{cid}/pilot-report", expect=200).json()
    assert data["budget"]["limit_fen"] == 16000
    assert data["budget"]["within_cap"] is True
    assert data["assets"]["work_order_count"] == 1
    assert data["total_effort_minutes"] == 45
    assert len(data["effort_logs"]) == 1
    assert data["evaluation"]["verdict"] == "USABLE"
    assert data["evaluation"]["score"] == 4
    assert len(data["checklist"]) == 8
    by_id = {item["id"]: item for item in data["checklist"]}
    assert by_id["budget_cap"]["status"] == "PASS"
    assert by_id["business_value"]["status"] == "PASS"


def test_material_state_atlas_versioning_and_multiview_adapter(studio: Studio) -> None:
    from tests.studio.conftest import make_png

    # 1. Two-phase upload a PRODUCT_VISUAL asset (FRONT panel)
    png1 = make_png(seed=11)
    init1 = studio.call(
        "POST",
        "/uploads/init",
        expect=201,
        json={"filename": "front.png", "mime": "image/png", "size": len(png1), "purpose": {"asset_type": "PRODUCT_VISUAL", "name": "Body Lotion 200ml", "panel_code": "FRONT"}},
    ).json()
    put1 = studio.client.put(init1["upload_url"], content=png1)
    assert put1.status_code == 200
    done1 = studio.call("POST", f"/uploads/{init1['upload_id']}/complete", expect=200).json()
    assert done1["status"] == "INGESTED"
    asset_id = done1["detail"]["asset_id"]

    # 2. Upload independent EXTRUDED and EVEN_LAYER (normalized to THIN_LAYER) material state images
    for seed, state_kind in ((12, "EXTRUDED"), (13, "EVEN_LAYER")):
        raw = make_png(seed=seed)
        up = studio.call(
            "POST",
            "/uploads/init",
            expect=201,
            json={"filename": f"{state_kind}.png", "mime": "image/png", "size": len(raw), "purpose": {"asset_type": "REFERENCE_UPLOAD", "name": state_kind, "panel_code": state_kind}},
        ).json()
        assert studio.client.put(up["upload_url"], content=raw).status_code == 200
        assert studio.call("POST", f"/uploads/{up['upload_id']}/complete", expect=200).json()["status"] == "INGESTED"
        ver = studio.call(
            "POST",
            f"/assets/{asset_id}/material-states",
            expect=201,
            json={"state_kind": state_kind, "upload_id": up["upload_id"]},
        ).json()
        assert ver["version_no"] >= 2

    # 3. Verify immutable version history now has v1 -> v2 -> v3 and both material states attached
    asset_detail = studio.call("GET", f"/assets/{asset_id}", expect=200).json()
    assert len(asset_detail["versions"]) == 3
    latest_ver = studio.call("GET", f"/assets/{asset_id}/versions/{asset_detail['current_version_id']}", expect=200).json()
    by_state = {m["state_kind"]: m["panel_id"] for m in latest_ver["material_states"]}
    assert set(by_state.keys()) == {"EXTRUDED", "SPREAD", "THIN_LAYER"}
    assert by_state["EXTRUDED"] is not None
    assert by_state["THIN_LAYER"] is not None
    assert by_state["EXTRUDED"] != by_state["THIN_LAYER"]
    assert by_state["SPREAD"] is None


def test_adcraft_provider_bridge_sync_and_mock_execution(studio: Studio) -> None:
    from app.studio.generation import adapters as gen_adapters

    # 1. Inspect bridge status (must not leak raw keys)
    st = studio.call("GET", "/providers/bridge-status", expect=200).json()
    assert st["image"]["provider_id"] == "adcraft-image"
    assert st["video"]["provider_id"] == "adcraft-video"
    assert "api_key" not in st["image"]
    assert "api_key" not in st["video"]

    # 2. One-click sync binds image.panel & video.i2v to AdCraft bridge with pilot pricing
    synced = studio.call("POST", "/providers/sync-adcraft", expect=200).json()
    by_code = {c["code"]: c for c in synced["capabilities"]}
    assert by_code["image.panel"]["provider_id"] == "adcraft-image"
    assert by_code["image.panel"]["price_fen"] == 30
    assert by_code["video.i2v"]["provider_id"] == "adcraft-video"
    assert by_code["video.i2v"]["price_fen"] == 100

    # 3. Verify AdCraftBridgeAdapter in mock mode produces valid PNG and valid MP4 (ftyp)
    img_adapter = gen_adapters.get_adapter("adcraft-image", {"MEDIA_MODE": "mock"})
    assert img_adapter.missing_config() == []
    sub_img = img_adapter.submit(
        gen_adapters.SubmitRequest(
            capability={"code": "image.panel", "model_id": "seedream-mock"},
            prompt="Body lotion studio hero front",
            params={"aspect": "9:16"},
            references=[],
            client_request_key="req-img-001",
        )
    )
    assert sub_img.outcome == "ACCEPTED" and sub_img.provider_job_id
    q_img = img_adapter.query(sub_img.provider_job_id)
    assert q_img.status == "SUCCEEDED" and q_img.output_url
    raw_png = img_adapter.download(q_img.output_url, 10 * 1024 * 1024)
    assert raw_png[:8] == b"\x89PNG\r\n\x1a\n"
    assert img_adapter.lookup("req-img-001").state == "FOUND"

    vid_adapter = gen_adapters.get_adapter("adcraft-video", {"MEDIA_MODE": "mock"})
    sub_vid = vid_adapter.submit(
        gen_adapters.SubmitRequest(
            capability={"code": "video.i2v", "model_id": "seedance-mock"},
            prompt="Hand squeezing body lotion onto forearm",
            params={"aspect": "9:16", "duration_ms": 2500},
            references=[],
            client_request_key="req-vid-001",
        )
    )
    assert sub_vid.outcome == "ACCEPTED" and sub_vid.provider_job_id
    q_vid = vid_adapter.query(sub_vid.provider_job_id)
    assert q_vid.status == "SUCCEEDED" and q_vid.output_url
    raw_mp4 = vid_adapter.download(q_vid.output_url, 10 * 1024 * 1024)
    assert raw_mp4[4:8] == b"ftyp"

    # 4. Real mode without API key must explicitly report missing config
    real_img = gen_adapters.get_adapter("adcraft-image", {"MEDIA_MODE": "real", "IMAGE_GENERATION_API_KEY": ""})
    assert any("IMAGE_GENERATION_API_KEY" in m for m in real_img.missing_config())


def test_director_local_workflow_a0_to_g1_and_asset_plan(studio: Studio) -> None:
    # 1. Create Body Lotion 15s 6-shot pilot campaign
    camp = studio.call(
        "POST",
        "/campaigns",
        expect=201,
        json={
            "name": "身体乳 15s A0-A9 闭环验证",
            "brief": {
                "product": "柔润修护身体乳（开盖挤压软管装 200ml）",
                "objective": "验证 A0-A9 导演编排、RP-1 与 G1 审批闭环",
                "packaging_type": "flip_top_squeeze",
                "aspect": "9:16",
                "duration_sec": 15,
            },
        },
    ).json()
    cid = camp["id"]

    # 2. Local advance (mock mode): A0 Brief -> A1||A2 -> A0 ResearchEval -> A3 Treatments -> A0 CreativeDecision -> stops at RP1_REVIEW
    r1 = studio.call("POST", f"/campaigns/{cid}/pipeline/advance", expect=200, json={"mode": "mock", "max_steps": 12}).json()
    assert r1["workflow_step"]["stage"] == "RP1_REVIEW"
    assert r1["workflow_step"]["status"] == "WAITING_HUMAN"

    # Verify all A0-A3 artifacts were created & schema-validated
    arts = studio.call("GET", f"/campaigns/{cid}/artifacts", expect=200).json()
    art_types = {a["artifact_type"] for a in arts}
    assert {"BriefAnalysis", "ProductIntelligence", "FactLedger", "ClaimRegister", "ProductStateDictionary", "AudienceBible", "ResearchEvaluation", "TreatmentCollection", "CreativeDecisionPack"} <= art_types

    # 3. Approve RP-1 (PRODUCT_FACT + CLAIM) using a reviewer (owner approves service-created artifacts)
    all_approvals = studio.call("GET", "/approvals", expect=200).json()
    rp1_rows = [a for a in all_approvals if a.get("campaign_id") == cid and a["gate_code"] in ("PRODUCT_FACT", "CLAIM")]
    assert len(rp1_rows) == 2
    for row in rp1_rows:
        studio.call(
            "POST",
            f"/approvals/{row['id']}/decisions",
            expect=201,
            json={"decision": "APPROVED", "artifact_version_id": row["artifact_version_id"], "content_hash": row["content_hash"], "comment": "RP-1 ok"},
        )

    # 4. Advance to TREATMENT_SELECTION, then editor picks T1, and another approver approves G1
    r2 = studio.call("POST", f"/campaigns/{cid}/pipeline/advance", expect=200, json={"mode": "mock"}).json()
    assert r2["workflow_step"]["stage"] == "TREATMENT_SELECTION"

    sel = studio.call("POST", f"/campaigns/{cid}/treatment-selection", who="EDITOR", expect=201, json={"treatment_id": "T1"}).json()
    assert sel["artifact"]["artifact_type"] == "TreatmentSelection"

    # Advance creates G1 approval request; owner approves G1
    r3 = studio.call("POST", f"/campaigns/{cid}/pipeline/advance", expect=200, json={"mode": "mock"}).json()
    assert r3["workflow_step"]["stage"] == "G1_REVIEW"
    g1_rows = [a for a in studio.call("GET", "/approvals", expect=200).json() if a.get("campaign_id") == cid and a["gate_code"] == "G1"]
    assert len(g1_rows) == 1
    studio.call(
        "POST",
        f"/approvals/{g1_rows[0]['id']}/decisions",
        expect=201,
        json={"decision": "APPROVED", "artifact_version_id": g1_rows[0]["artifact_version_id"], "content_hash": g1_rows[0]["content_hash"], "comment": "G1 ok"},
    )

    # 5. Advance runs A0 DirectorPackage -> validates AssetWorkOrderPlan -> creates work orders + A4/A5/A6 -> ASSET_PRODUCTION_DONE
    r4 = studio.call("POST", f"/campaigns/{cid}/pipeline/advance", expect=200, json={"mode": "mock", "max_steps": 12}).json()
    assert r4["workflow_step"]["stage"] == "ASSET_PRODUCTION_DONE"
    assert r4["workflow_step"]["status"] == "COMPLETED"
    wos = studio.call("GET", f"/assets/work-orders?campaign_id={cid}", expect=200).json()
    assert {w["asset_type"] for w in wos} == {"PERSONA_MASTER", "BACKGROUND", "PRODUCT_VISUAL"}



