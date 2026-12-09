"""Tests for persisted Auto Mode orchestration and endpoints."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from app.auth.clerk import AuthenticatedUser
from app.auth.obac import ObacService, resolve_optional_user
from app.core.config import Settings
from app.main import create_app
from app.persistence.database import create_v2_database
from app.services.agent_canvas_auto_mode import (
    AgentCanvasAutoModeService,
    AutoModeStartRequestV2,
    compose_auto_mode_prompt,
    milestone_for_stage,
)


TEST_USER = AuthenticatedUser(
    user_id="user_auto_mode",
    email="auto@example.com",
    display_name="Auto Tester",
)


def _make_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    settings = Settings(media_data_dir=tmp_path / "runtime")
    app = create_app(settings)

    def _override_user() -> AuthenticatedUser:
        service = getattr(app.state, "obac_service", None)
        if not isinstance(service, ObacService):
            service = ObacService(create_v2_database(settings.media_data_dir).session_factory)
            app.state.obac_service = service
        service.sync_user(TEST_USER)
        return TEST_USER

    app.dependency_overrides[resolve_optional_user] = _override_user
    return TestClient(app)


def test_milestone_mapping_and_prompt_composition() -> None:
    assert milestone_for_stage("intake") == "script"
    assert milestone_for_stage("product") == "assets"
    assert milestone_for_stage("storyboard_grids") == "storyboard"
    assert milestone_for_stage("videos") == "videos"
    assert milestone_for_stage("editing") == "edit"
    assert milestone_for_stage("completed") == "completed"

    prompt = compose_auto_mode_prompt(
        AutoModeStartRequestV2(
            prompt="为便携咖啡机做一条 15 秒清晨广告",
            aspect_ratio="9:16",
            duration="15s",
            style_strategy="cinematic",
            response_locale="zh-CN",
        ),
        product_brand="AeroBrew",
        product_name="AeroBrew Pocket",
        product_description="15Bar 手压萃取",
    )
    assert "AeroBrew" in prompt
    assert "9:16" in prompt
    assert "15s" in prompt


def test_auto_mode_lifecycle_start_pause_resume_and_chat_takeover(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _make_client(tmp_path, monkeypatch) as client:
        project_res = client.post(
            "/api/v2/projects",
            json={"name": "Auto Mode Project", "mode": "creation"},
            headers={"Idempotency-Key": "create-auto-proj-1"},
        )
        assert project_res.status_code == 201, project_res.text
        workflow_id = project_res.json()["workflow_id"]

        # Initial status is idle
        status_res = client.get(f"/api/v2/workflows/{workflow_id}/auto-mode")
        assert status_res.status_code == 200
        assert status_res.json()["status"] == "idle"

        # Start Auto Mode
        start_res = client.post(
            f"/api/v2/workflows/{workflow_id}/auto-mode/start",
            json={
                "prompt": "15 second cinematic espresso maker commercial",
                "aspect_ratio": "9:16",
                "duration": "15s",
                "style_strategy": "cinematic",
                "response_locale": "en",
            },
        )
        assert start_res.status_code == 200, start_res.text
        started = start_res.json()
        assert started["status"] == "running"
        assert started["current_milestone"] == "script"
        assert len(started["decision_log"]) == 1

        # Verify automatic media execution mode was enabled
        settings_res = client.get(f"/api/v2/workflows/{workflow_id}/agent-settings")
        assert settings_res.status_code == 200
        assert settings_res.json()["media_execution_mode"] == "automatic"

        # Pause & Resume
        pause_res = client.post(
            f"/api/v2/workflows/{workflow_id}/auto-mode/pause",
            json={"reason": "Manual tweak"},
        )
        assert pause_res.status_code == 200
        assert pause_res.json()["status"] == "paused"

        resume_res = client.post(f"/api/v2/workflows/{workflow_id}/auto-mode/resume")
        assert resume_res.status_code == 200
        assert resume_res.json()["status"] == "running"

        # Sending a manual chat message automatically pauses Auto Mode
        chat_res = client.post(
            f"/api/v2/workflows/{workflow_id}/chat/messages",
            json={"text": "Change shot 2 to warmer lighting"},
            headers={"Idempotency-Key": "manual-takeover-1"},
        )
        assert chat_res.status_code == 202, chat_res.text
        after_chat = client.get(f"/api/v2/workflows/{workflow_id}/auto-mode").json()
        assert after_chat["status"] == "paused"


def test_auto_mode_tick_completes_when_editing_export_finishes(tmp_path: Path) -> None:
    data_dir = tmp_path / "runtime"
    (data_dir / "v2").mkdir(parents=True, exist_ok=True)
    db = create_v2_database(data_dir)
    from app.persistence.schema import upgrade_v2_schema

    upgrade_v2_schema(db)
    service = AgentCanvasAutoModeService(db)
    service._upsert(
        service.get("wf-export").model_copy(
            update={"status": "running", "prompt": "Test prompt", "response_locale": "zh-CN"}
        )
    )

    fake_editing_node = SimpleNamespace(
        node_id="node-edit-1",
        node_type="editing",
        status="ready",
        structured_content={
            "latest_export": {
                "status": "completed",
                "export_id": "exp-1",
                "asset_id": "asset-mp4-1",
                "version_id": "ver-mp4-1",
            }
        },
    )
    fake_runtime = SimpleNamespace(
        auto_run_dispatcher=SimpleNamespace(run_once=lambda: None),
        conversations=SimpleNamespace(
            get_creative_session=lambda _wf: SimpleNamespace(
                production_journey=SimpleNamespace(stage="editing")
            ),
            get_timeline=lambda _wf: SimpleNamespace(turns=(), decision_bundles=(), proposals=()),
        ),
        workflows=SimpleNamespace(
            get_workflow=lambda _wf: SimpleNamespace(nodes=(fake_editing_node,))
        ),
        guided_interactions=SimpleNamespace(get_current=lambda _wf: None),
    )
    done = service.tick(
        "wf-export",
        runtime=fake_runtime,
        schedule_turn=lambda _wf, _t: None,
        schedule_continuation=lambda: None,
        schedule_export=lambda _e: None,
    )
    assert done.status == "completed"
    assert done.current_milestone == "completed"
    assert done.export_asset_id == "asset-mp4-1"
    assert done.export_url == "/api/v2/assets/asset-mp4-1/content?v=ver-mp4-1"
