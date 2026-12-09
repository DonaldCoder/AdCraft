"""Tests for Character, Scene, and Prop specialist Agent chat."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.services.asset_specialist_chat import (
    AssetSpecialistChatContextV2,
    AssetSpecialistChatError,
    AssetSpecialistChatRequestV2,
    _SPECIALISTS,
    _build_system_prompt,
    run_asset_specialist_chat,
)


@pytest.mark.parametrize(
    ("role", "expected_skill_id"),
    [
        ("character", "video_agent_character_design"),
        ("scene", "video_agent_scene_design"),
        ("prop", "video_agent_prop_design"),
    ],
)
def test_specialist_chat_loads_skill_and_replies_in_fake_mode(
    role: str,
    expected_skill_id: str,
) -> None:
    settings = Settings(agent_runtime_mode="fake")
    context = AssetSpecialistChatContextV2(
        entity_id="ent_1",
        display_name="Neon Coffee Bar",
        entity_type=role,
        library_category=f"{role}s",
        tags=("cyber", "night"),
        related_names=("Hero Espresso Machine",),
    )
    prompt = _build_system_prompt(
        _SPECIALISTS[role],  # type: ignore[index]
        locale="zh-CN",
        asset_context=context,
    )
    assert expected_skill_id in prompt
    assert "Neon Coffee Bar" in prompt
    assert "Hero Espresso Machine" in prompt

    response = run_asset_specialist_chat(
        AssetSpecialistChatRequestV2(
            role=role,  # type: ignore[arg-type]
            message="请帮我细化视觉风格与生图提示词",
            locale="zh-CN",
            asset_context=context,
        ),
        settings=settings,
    )
    assert response.role == role
    assert response.skill_id == expected_skill_id
    assert "Neon Coffee Bar" in response.reply


def test_specialist_chat_returns_409_when_no_text_provider_configured() -> None:
    settings = Settings(
        agent_runtime_mode="real",
        llm_api_key=None,
        siliconflow_api_key=None,
        openrouter_api_key=None,
    )
    with pytest.raises(AssetSpecialistChatError) as exc_info:
        run_asset_specialist_chat(
            AssetSpecialistChatRequestV2(
                role="prop",
                message="Design a brass pocket watch prop",
                locale="en-US",
            ),
            settings=settings,
        )
    assert exc_info.value.code == "provider_credentials_missing"
    assert exc_info.value.status_code == 409
