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
