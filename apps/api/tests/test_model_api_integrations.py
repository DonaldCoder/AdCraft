"""Unit tests for Ark Agent Plan, ZZAI video/audio, storyboard continuity, and reference image downscaling."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import struct
import zlib

import httpx
import pytest

from app.core.config import Settings
from app.schemas.agent_operation_recovery import AgentOperationPolicyV2
from app.services.agent_model_execution_policy import resolve_agent_model_execution_policy
from app.services.agent_operation_policy import apply_agent_model_output_token_headroom
from app.services.provider_model_catalog import _TRUSTED_MANIFESTS
from app.services.reference_image_payload import bounded_reference_image_data_url
from app.services.v2_agent_structured_validation import _canonicalize_profile_value
from app.services.zzai_native_adapter import ZZaiNativeTransport, _validate_public_media_url
from app.tools.bgm_provider_factory import (
    build_bgm_provider_adapter,
    is_supported_bgm_provider,
)
from app.tools.media_provider_protocol import MediaApiError
from app.tools.zzai_audio import ZZaiAudioAdapter, build_zzai_audio_payload
from app.tools.zzai_video import ZZaiVideoClient


def _make_tiny_png(width: int = 8, height: int = 8) -> bytes:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x80\x40\x20" * width for _ in range(height))
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"")


def test_ark_agent_plan_catalog_and_deepseek_policies() -> None:
    by_ref = {f"{m.provider_id}:{m.provider_model_id}": m for m in _TRUSTED_MANIFESTS}
    assert "volcengine_ark:deepseek-v4.1-flash" in by_ref
    assert "volcengine_ark:doubao-seed-2.0-mini" in by_ref
    assert "volcengine_ark:doubao-seedream-5.5" in by_ref
    assert "zzai:seedance-2.0-mini-t2v" in by_ref
    assert "zzai:mureka-v9-bgm" in by_ref
    assert "zzai:mureka-v9.5-instrumental" in by_ref
    assert "zzai:doubao-seed-audio-1.5" in by_ref

    seedream = by_ref["volcengine_ark:doubao-seedream-5.5"]
    assert seedream.capability_metadata["supported_sizes_by_aspect_ratio"]["16:9"] == "2560x1440"
    assert seedream.capability_metadata["supported_sizes_by_aspect_ratio"]["9:16"] == "1440x2560"

    deepseek = by_ref["volcengine_ark:deepseek-v4.1-flash"]
    op_policy = AgentOperationPolicyV2(
        policy_id="agent.test.v1",
        operation="propose_script_options",
        contract_id="V2ScriptOptions",
        policy_class="proposal",
        hard_deadline_seconds=360,
        primary_timeout_seconds=190,
        recovery_timeout_seconds=140,
        persistence_reserve_seconds=30,
        max_model_submissions=2,
        recovery_mode="transport_retry_or_structured_repair",
        max_output_tokens=3072,
        reasoning_mode="deep",
        enable_thinking=True,
        thinking_budget_tokens=2048,
        transport_retry_limit=1,
        structured_repair_limit=1,
    )
    expanded = apply_agent_model_output_token_headroom(op_policy, "volcengine_ark:deepseek-v4.1-flash")
    assert expanded.max_output_tokens == 8192

    exec_policy = resolve_agent_model_execution_policy(
        model_ref="volcengine_ark:deepseek-v4.1-flash",
        operation_policy=expanded,
        capability_metadata=deepseek.capability_metadata,
    )
    assert exec_policy.reasoning_effort == "low"
    assert exec_policy.max_output_tokens == 8192


def test_storyboard_continuity_canonicalization() -> None:
    value = {
        "segments": [
            {"order": 1, "end_state": "Bottle lands on wet marble counter.", "continuity_from_previous": None},
            {"order": 2, "end_state": "Hand lifts bottle.", "continuity_from_previous": ""},
        ]
    }
    normalized = _canonicalize_profile_value("storyboard_sequence_window_parity_v1", {}, value)
    assert "Bottle lands on wet marble counter." in normalized["segments"][1]["continuity_from_previous"]


def test_zzai_video_client_t2v_multi_upload_and_poll() -> None:
    captured: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/files/upload":
            captured.append((request.method, str(request.url), {}))
            return httpx.Response(200, json={"url": "https://cdn.seedance.nz/ref-1.png"})
        if request.method == "POST" and request.url.path == "/v1/videos":
            body = json.loads(request.content.decode("utf-8"))
            captured.append((request.method, str(request.url), body))
            assert "Idempotency-Key" in request.headers
            return httpx.Response(200, json={"id": "zz-task-1"})
        if request.method == "GET" and request.url.path == "/v1/videos/zz-task-1":
            return httpx.Response(
                200,
                json={"id": "zz-task-1", "status": "completed", "metadata": {"url": "https://cdn.seedance.nz/out.mp4"}},
            )
        return httpx.Response(404)

    settings = Settings(zzai_api_key="test-zzai-key")
    client = ZZaiVideoClient(settings, transport=httpx.MockTransport(handler))

    # No references -> -t2v
    res_t2v = client.submit(
        {"model": "seedance-2.0-mini-t2v", "content": [{"type": "text", "text": "Sunrise"}], "duration": 5}
    )
    assert res_t2v["task_id"] == "zz-task-1"
    assert captured[-1][2]["model"] == "seedance-2.0-mini-t2v"
    assert captured[-1][2]["enhance_prompt"] is False
    assert captured[-1][2]["metadata"]["generate_audio"] is False

    # Data URL reference -> uploads to /v1/files/upload and switches to -multi
    png_b64 = base64.b64encode(_make_tiny_png()).decode("ascii")
    res_multi = client.submit(
        {
            "model": "seedance-2.0-mini-t2v",
            "content": [
                {"type": "text", "text": "Keep bottle"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png_b64}"}},
            ],
            "duration": 6,
            "generate_audio": True,
        }
    )
    assert res_multi["task_id"] == "zz-task-1"
    assert captured[-1][2]["model"] == "seedance-2.0-mini-multi"
    assert captured[-1][2]["seconds"] == "6"
    assert captured[-1][2]["metadata"]["generate_audio"] is True
    assert captured[-1][2]["metadata"]["content"][0]["image_url"]["url"] == "https://cdn.seedance.nz/ref-1.png"

    polled = client.poll("zz-task-1")
    assert polled["status"] == "succeeded"
    assert polled["content"]["video_url"] == "https://cdn.seedance.nz/out.mp4"


def test_zzai_ssrf_blocks_private_hosts_and_strips_auth_on_download() -> None:
    with pytest.raises(MediaApiError):
        _validate_public_media_url("http://127.0.0.1/secret.mp4")
    with pytest.raises(MediaApiError):
        _validate_public_media_url("http://localhost:8000/internal.mp4")

    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization"))
        return httpx.Response(200, content=b"mp4-bytes", headers={"content-type": "video/mp4"})

    transport = ZZaiNativeTransport(Settings(zzai_api_key="secret-key"), http_transport=httpx.MockTransport(handler))
    downloaded = transport.download("https://1.1.1.1/video.mp4")
    assert seen_auth == [None]
    assert base64.b64decode(downloaded["value"]) == b"mp4-bytes"


def test_zzai_audio_payloads_factory_and_non_audio_rejection(tmp_path: Path) -> None:
    assert build_zzai_audio_payload("Warm piano", "mureka-v9-bgm")["metadata"] == {"n": 1, "stream": False}
    assert "metadata" not in build_zzai_audio_payload("Strings", "mureka-v9.5-instrumental")
    assert build_zzai_audio_payload("Voice", "doubao-seed-audio-1.5")["metadata"]["format"] == "mp3"

    settings = Settings(zzai_api_key="test-zzai-key", bgm_provider="zzai")
    assert is_supported_bgm_provider(settings) is True
    adapter = build_bgm_provider_adapter(settings, tmp_path)
    assert isinstance(adapter, ZZaiAudioAdapter)

    def bad_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/audio/generations/task-html":
            return httpx.Response(
                200,
                json={"status": "SUCCEEDED", "data": {"result_url": "https://1.1.1.1/error.html"}},
            )
        return httpx.Response(200, content=b"<html>403 Forbidden</html>", headers={"content-type": "text/html"})

    bad_adapter = ZZaiAudioAdapter(settings, tmp_path, transport=httpx.MockTransport(bad_handler))
    with pytest.raises(MediaApiError, match="non-audio"):
        bad_adapter.retrieve_bgm_audio_task("task-html", workflow_id="wf-1", provider_payload={})


def test_bounded_reference_image_data_url_preserves_original(tmp_path: Path) -> None:
    src = tmp_path / "ref.png"
    original_bytes = _make_tiny_png(32, 32)
    src.write_bytes(original_bytes)
    data_url = bounded_reference_image_data_url(src, max_bytes=16_384)
    assert data_url.startswith("data:image/png;base64,")
    assert len(data_url.encode("utf-8")) <= 16_384
    assert src.read_bytes() == original_bytes


def test_scene_multiview_completes_fewer_than_nine_authored_views() -> None:
    from app.schemas.agent_canvas_role_prompt_preparation import (
        SceneBoardRoleBriefV2,
        SceneViewDirectionV2,
    )
    from app.services.agent_canvas_role_prompt_compiler import _scene_views

    brief = SceneBoardRoleBriefV2(
        environment_identity="Public beach at midday",
        spatial_logic="Waterline rising to dry sand and sunshade",
        lighting="Bright hard midday sun",
        materials="Wet sand, dry sand, canvas",
        atmosphere="Clear summer noon",
        style_description="Photographic coastal daylight",
        views=tuple(f"View {i}" for i in range(1, 8)),
        view_plan=tuple(
            SceneViewDirectionV2(
                view_or_zone=f"Zone {i}",
                camera_position="Shoreline",
                camera_direction="Toward horizon",
                framing="Wide",
                visible_anchors=("wet sand", "sunshade"),
                spatial_details=f"Detailed plate {i}",
            )
            for i in range(1, 8)
        ),
    )
    views = _scene_views(brief)
    assert len(views) == 9
    assert views[0].view_or_zone == "Zone 1"
    assert views[6].view_or_zone == "Zone 7"
    assert len({v.spatial_details for v in views}) == 9
