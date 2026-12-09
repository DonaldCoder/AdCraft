"""Direct specialist Agent chat for Character, Scene, and Prop assets."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings
from app.services.model_resolution import ModelResolutionService
from app.services.provider_credentials import normalize_credential_value


AssetSpecialistRoleV2 = Literal["character", "scene", "prop"]


@dataclass(frozen=True)
class _SpecialistSpec:
    role: AssetSpecialistRoleV2
    skill_id: str
    skill_path: str
    title_en: str
    title_zh: str


_SPECIALISTS: dict[AssetSpecialistRoleV2, _SpecialistSpec] = {
    "character": _SpecialistSpec(
        role="character",
        skill_id="video_agent_character_design",
        skill_path="agent/skills/video_agent_character_design/SKILL.md",
        title_en="Character Designer",
        title_zh="角色设计师",
    ),
    "scene": _SpecialistSpec(
        role="scene",
        skill_id="video_agent_scene_design",
        skill_path="agent/skills/video_agent_scene_design/SKILL.md",
        title_en="Scene Designer",
        title_zh="场景设计师",
    ),
    "prop": _SpecialistSpec(
        role="prop",
        skill_id="video_agent_prop_design",
        skill_path="agent/skills/video_agent_prop_design/SKILL.md",
        title_en="Prop Designer",
        title_zh="道具设计师",
    ),
}

_API_ROOT = Path(__file__).resolve().parents[2]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AssetSpecialistChatMessageV2(_StrictModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8_000)


class AssetSpecialistChatContextV2(_StrictModel):
    entity_id: str | None = Field(default=None, max_length=160)
    display_name: str = Field(min_length=1, max_length=256)
    entity_type: str | None = Field(default=None, max_length=64)
    library_category: str | None = Field(default=None, max_length=64)
    tags: tuple[str, ...] = Field(default=(), max_length=24)
    related_names: tuple[str, ...] = Field(default=(), max_length=16)


class AssetSpecialistChatRequestV2(_StrictModel):
    role: AssetSpecialistRoleV2
    message: str = Field(min_length=1, max_length=8_000)
    history: tuple[AssetSpecialistChatMessageV2, ...] = Field(default=(), max_length=24)
    locale: str | None = Field(default=None, max_length=32)
    asset_context: AssetSpecialistChatContextV2 | None = None


class AssetSpecialistChatResponseV2(_StrictModel):
    role: AssetSpecialistRoleV2
    skill_id: str
    model_ref: str
    reply: str


class AssetSpecialistChatError(RuntimeError):
    def __init__(self, code: str, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _load_skill_body(skill_path: str) -> str:
    full_path = _API_ROOT / skill_path
    if not full_path.is_file():
        return ""
    raw = full_path.read_text(encoding="utf-8").strip()
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            return parts[2].strip()
    return raw


def _build_system_prompt(
    spec: _SpecialistSpec,
    *,
    locale: str | None,
    asset_context: AssetSpecialistChatContextV2 | None,
) -> str:
    skill_body = _load_skill_body(spec.skill_path)
    response_locale = locale or "zh-CN"
    sections = [
        f"You are AdCraft's {spec.title_en} ({spec.title_zh}) inside the Asset Library workspace.",
        f"Respond directly to the user in {response_locale} with concise, actionable visual design guidance, concrete attributes, and ready-to-use image generation prompts when helpful.",
    ]
    if skill_body:
        sections.append(f"## Specialist Guidelines ({spec.skill_id})\n{skill_body}")
    if asset_context is not None:
        lines = [f"- Name: {asset_context.display_name}"]
        if asset_context.entity_type:
            lines.append(f"- Entity type: {asset_context.entity_type}")
        if asset_context.library_category:
            lines.append(f"- Category: {asset_context.library_category}")
        if asset_context.tags:
            lines.append(f"- Tags: {', '.join(asset_context.tags)}")
        if asset_context.related_names:
            lines.append(f"- Related assets: {', '.join(asset_context.related_names)}")
        sections.append("## Referenced Asset Context\n" + "\n".join(lines))
    return "\n\n".join(sections)


def _chat_completions_url(base_url: str) -> str:
    parsed = urlsplit(base_url.strip())
    path = parsed.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path = f"{path}/chat/completions"
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def _resolve_provider_target(
    settings: Settings,
    model_resolution: ModelResolutionService | None,
) -> tuple[str, str, str, str]:
    """Return (provider_id, model_ref, provider_model_id, api_key, endpoint)."""
    if settings.agent_runtime_mode == "fake":
        return ("fake", "fake:specialist-chat", "specialist-chat", "")

    provider_id: str | None = None
    model_ref: str | None = None
    provider_model_id: str | None = None

    if model_resolution is not None:
        try:
            resolved = model_resolution.resolve_selection(
                node_type="text",
                model_selection_mode="default",
                model_ref=None,
            )
            provider_id = resolved.provider_id
            model_ref = resolved.model_ref
            provider_model_id = resolved.provider_model_id
        except Exception:
            provider_id = None

    if provider_id == "fake":
        return ("fake", model_ref or "fake:specialist-chat", provider_model_id or "specialist-chat", "")

    candidates: list[tuple[str, str | None, str | None, str]] = [
        (
            "openrouter",
            settings.openrouter_api_key,
            settings.openrouter_text_base_url,
            provider_model_id or settings.llm_front_desk_model or "openai/gpt-4o-mini",
        ),
        (
            "siliconflow",
            settings.siliconflow_api_key,
            settings.siliconflow_base_url,
            provider_model_id or settings.llm_front_desk_model or "Qwen/Qwen2.5-72B-Instruct",
        ),
        (
            "volcengine_ark",
            settings.llm_api_key,
            settings.llm_base_url,
            provider_model_id or settings.llm_front_desk_model,
        ),
    ]

    if provider_id is not None:
        candidates.sort(key=lambda item: 0 if item[0] == provider_id else 1)

    for cand_provider, raw_key, base_url, cand_model in candidates:
        if raw_key and base_url and cand_model:
            key = normalize_credential_value(raw_key)
            ref = model_ref if provider_id == cand_provider and model_ref else f"{cand_provider}:{cand_model}"
            return (cand_provider, ref, cand_model, f"{key}\n{_chat_completions_url(base_url)}")

    raise AssetSpecialistChatError(
        "provider_credentials_missing",
        "No text model provider is configured. Please configure an API key in API Space.",
        status_code=409,
    )


def run_asset_specialist_chat(
    request: AssetSpecialistChatRequestV2,
    *,
    settings: Settings,
    model_resolution: ModelResolutionService | None = None,
) -> AssetSpecialistChatResponseV2:
    spec = _SPECIALISTS[request.role]
    provider_id, model_ref, provider_model_id, packed_target = _resolve_provider_target(
        settings,
        model_resolution,
    )
    if provider_id == "fake":
        context_note = (
            f" (Asset: {request.asset_context.display_name})"
            if request.asset_context is not None
            else ""
        )
        is_zh = (request.locale or "zh-CN").lower().startswith("zh")
        reply = (
            f"[{spec.title_zh}{context_note}] 已收到你的需求：{request.message}"
            if is_zh
            else f"[{spec.title_en}{context_note}] Received your brief: {request.message}"
        )
        return AssetSpecialistChatResponseV2(
            role=request.role,
            skill_id=spec.skill_id,
            model_ref=model_ref,
            reply=reply,
        )

    api_key, endpoint = packed_target.split("\n", 1)
    system_prompt = _build_system_prompt(
        spec,
        locale=request.locale,
        asset_context=request.asset_context,
    )
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for item in request.history:
        messages.append({"role": item.role, "content": item.content})
    messages.append({"role": "user", "content": request.message})

    try:
        response = httpx.post(
            endpoint,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": provider_model_id,
                "messages": messages,
                "temperature": 0.7,
            },
            timeout=60.0,
        )
    except httpx.HTTPError as error:
        raise AssetSpecialistChatError(
            "provider_transport_failed",
            "Unable to reach the configured text model provider.",
            status_code=502,
        ) from error

    if response.status_code in {401, 403}:
        raise AssetSpecialistChatError(
            "provider_credentials_invalid",
            "The configured text model API key was rejected by the provider.",
            status_code=422,
        )
    if response.status_code >= 400:
        raise AssetSpecialistChatError(
            "provider_request_failed",
            f"Text model provider returned status {response.status_code}.",
            status_code=502,
        )

    try:
        data = response.json()
        content = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise AssetSpecialistChatError(
            "provider_response_invalid",
            "Text model provider returned an unexpected response.",
            status_code=502,
        ) from error

    if isinstance(content, list):
        reply_text = "".join(
            str(part.get("text", "")) for part in content if isinstance(part, dict)
        ).strip()
    else:
        reply_text = str(content or "").strip()

    if not reply_text:
        raise AssetSpecialistChatError(
            "provider_response_empty",
            "Text model provider returned an empty reply.",
            status_code=502,
        )

    return AssetSpecialistChatResponseV2(
        role=request.role,
        skill_id=spec.skill_id,
        model_ref=model_ref,
        reply=reply_text,
    )
