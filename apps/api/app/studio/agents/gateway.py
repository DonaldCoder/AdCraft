"""LLM Gateway: model-profile resolution, endpoint allowlist, OpenAI-compatible transport (design §15)."""

from __future__ import annotations

import ipaddress
import json
import math
import os
import socket
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.errors import StudioError
from app.studio.models import StudioAgentDefinition, StudioCampaign, StudioLlmProfile

PRESETS = {"openrouter": "openrouter.ai", "302ai": "api.302.ai"}
RETRYABLE = {"TRANSIENT_NETWORK", "RATE_LIMITED"}
ENV_PROFILE_ID = "env-default"


class LlmError(Exception):
    def __init__(self, code: str, message: str, *, retry_after: float | None = None, http_status: int | None = None) -> None:
        super().__init__(message)
        self.code, self.retry_after, self.http_status = code, retry_after, http_status

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE


@dataclass(frozen=True)
class ProfileSnapshot:
    id: str
    name: str
    preset: str
    base_url: str
    model: str
    secret_ref: str | None
    params: Mapping[str, Any]
    price_in: int
    price_out: int
    fallback_id: str | None = None
    source: str = "profile"


@dataclass
class LlmResult:
    text: str
    input_tokens: int
    output_tokens: int
    cost_fen: int
    latency_ms: int
    model: str
    profile_id: str
    meta: dict[str, Any] = field(default_factory=dict)


def _default_resolver(host: str) -> list[str]:
    return sorted({info[4][0] for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)})


def _blocked(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified


def validate_endpoint(base_url: str, preset: str, environ: Mapping[str, str], resolver: Callable[[str], list[str]] | None = None) -> str:
    """Return the normalised base URL or raise. Presets + explicit allowlist only; no private/metadata targets."""

    parts = urlsplit(base_url)
    host = (parts.hostname or "").lower()
    if parts.username or parts.password or parts.query or parts.fragment or not host:
        raise StudioError("LLM_ENDPOINT_FORBIDDEN", "Endpoint must be a plain URL without credentials or query.", 422)
    if preset == "ollama_dev":
        if environ.get("STUDIO_LLM_ALLOW_LOCAL") != "1":
            raise StudioError("LLM_ENDPOINT_FORBIDDEN", "Local models are dev-only (set STUDIO_LLM_ALLOW_LOCAL=1).", 422)
        if host not in ("localhost", "127.0.0.1"):
            raise StudioError("LLM_ENDPOINT_FORBIDDEN", "ollama_dev must point at localhost.", 422)
        return base_url.rstrip("/")
    allowed = set(PRESETS.values()) if preset in PRESETS else set()
    if preset == "custom":
        allowed = {h.strip().lower() for h in environ.get("STUDIO_LLM_ALLOWED_HOSTS", "").split(",") if h.strip()}
    elif preset in PRESETS and host != PRESETS[preset]:
        raise StudioError("LLM_ENDPOINT_FORBIDDEN", f"Preset {preset} only allows {PRESETS[preset]}.", 422)
    elif preset not in PRESETS:
        raise StudioError("LLM_ENDPOINT_FORBIDDEN", "Unknown preset.", 422)
    if host not in allowed:
        raise StudioError("LLM_ENDPOINT_FORBIDDEN", "Host is not on the allowlist.", 422)
    if parts.scheme != "https" or parts.port not in (None, 443):
        raise StudioError("LLM_ENDPOINT_FORBIDDEN", "Only https on port 443 is allowed.", 422)
    try:
        literal = ipaddress.ip_address(host)
        addresses = [str(literal)]
    except ValueError:
        try:
            addresses = (resolver or _default_resolver)(host)
        except OSError as error:
            raise StudioError("LLM_ENDPOINT_UNRESOLVABLE", "Host did not resolve.", 422) from error
    if not addresses or any(_blocked(a) for a in addresses):
        raise StudioError("LLM_ENDPOINT_FORBIDDEN", "Host resolves to a private, loopback or metadata address.", 422)
    return base_url.rstrip("/")


def snapshot(row: StudioLlmProfile) -> ProfileSnapshot:
    return ProfileSnapshot(row.id, row.name, row.preset, row.base_url, row.model, row.secret_ref, json.loads(row.params_json),
                           row.price_in_fen_per_mtok, row.price_out_fen_per_mtok, row.fallback_profile_id)


def resolve_profile(s: Session, campaign: StudioCampaign, definition: StudioAgentDefinition, params: Mapping[str, Any],
                    environ: Mapping[str, str] = os.environ) -> ProfileSnapshot:
    """Priority: task override > agent definition > Campaign brief > Workspace default > process environment default."""

    def by_id(profile_id: str) -> StudioLlmProfile:
        row = s.get(StudioLlmProfile, profile_id)
        if row is None or row.workspace_id != campaign.workspace_id or row.status != "ACTIVE":
            raise StudioError("LLM_PROFILE_NOT_FOUND", "Model profile is missing, inactive or in another workspace.", 409)
        return row

    if params.get("model_profile_id"):
        return snapshot(by_id(params["model_profile_id"]))
    pinned = json.loads(definition.model_config_json).get("llm_model_profile_id")
    if pinned:
        return snapshot(by_id(pinned))
    brief_profile = json.loads(campaign.brief_json).get("llm_profile_id")
    if brief_profile:
        return snapshot(by_id(brief_profile))
    default = s.scalar(select(StudioLlmProfile).where(StudioLlmProfile.workspace_id == campaign.workspace_id,
                                                       StudioLlmProfile.is_workspace_default == 1, StudioLlmProfile.status == "ACTIVE"))
    if default is not None:
        return snapshot(default)
    if environ.get("STUDIO_LLM_BASE_URL") and environ.get("STUDIO_LLM_MODEL"):
        return ProfileSnapshot(ENV_PROFILE_ID, "env-default", environ.get("STUDIO_LLM_PRESET", "custom"), environ["STUDIO_LLM_BASE_URL"],
                               environ["STUDIO_LLM_MODEL"], "STUDIO_LLM_API_KEY", {}, int(environ.get("STUDIO_LLM_PRICE_IN_FEN_PER_MTOK", "0")),
                               int(environ.get("STUDIO_LLM_PRICE_OUT_FEN_PER_MTOK", "0")), None, "environment")
    raise LlmError("LLM_NOT_CONFIGURED", "No model profile is configured for this task; add a workspace default profile.")


def cost_fen(profile: ProfileSnapshot, input_tokens: int, output_tokens: int) -> int:
    return math.ceil((input_tokens * profile.price_in + output_tokens * profile.price_out) / 1_000_000)


class LlmGateway:
    def __init__(self, *, transport: httpx.BaseTransport | None = None, environ: Mapping[str, str] | None = None,
                 resolver: Callable[[str], list[str]] | None = None, timeout_s: float = 120.0) -> None:
        self._transport = transport
        self._environ = environ if environ is not None else os.environ
        self._resolver = resolver
        self._timeout = timeout_s

    def complete(self, profile: ProfileSnapshot, messages: list[dict[str, str]], *, max_tokens: int, request_key: str,
                 timeout_s: float | None = None) -> LlmResult:
        try:
            base = validate_endpoint(profile.base_url, profile.preset, self._environ, self._resolver)
        except StudioError as error:
            raise LlmError("PROVIDER_REJECTED", error.message) from error
        key = self._environ.get(profile.secret_ref) if profile.secret_ref else None
        if profile.preset != "ollama_dev" and not key:
            raise LlmError("LLM_NOT_CONFIGURED", f"Secret {profile.secret_ref or '(none)'} is not set in the environment.")
        headers = {"Content-Type": "application/json", "X-Request-Key": request_key}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        body = {"model": profile.model, "messages": messages, "max_tokens": max_tokens, "response_format": {"type": "json_object"},
                **{k: v for k, v in profile.params.items() if k in ("temperature", "top_p", "seed")}}
        started = time.monotonic()
        try:
            with httpx.Client(transport=self._transport, timeout=timeout_s or self._timeout, follow_redirects=False) as client:
                response = client.post(base + "/chat/completions", headers=headers, json=body)
        except (httpx.TimeoutException, httpx.TransportError) as error:
            raise LlmError("TRANSIENT_NETWORK", f"Transport failure: {type(error).__name__}") from error
        latency = int((time.monotonic() - started) * 1000)
        status = response.status_code
        if status == 429:
            retry_after = response.headers.get("Retry-After")
            raise LlmError("RATE_LIMITED", "Rate limited.", retry_after=float(retry_after) if retry_after and retry_after.isdigit() else None, http_status=status)
        if status >= 500 or status in (408, 409):
            raise LlmError("TRANSIENT_NETWORK", f"Upstream {status}.", http_status=status)
        if status >= 400:
            text = response.text[:500].lower()
            code = "CONTENT_POLICY" if "content_policy" in text or "safety" in text else "PROVIDER_REJECTED"
            raise LlmError(code, f"Provider answered {status}.", http_status=status)
        try:
            payload = response.json()
            text = payload["choices"][0]["message"]["content"]
            usage = payload.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise LlmError("PROVIDER_REJECTED", "Malformed provider response.") from error
        tokens_in, tokens_out = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
        return LlmResult(text, tokens_in, tokens_out, cost_fen(profile, tokens_in, tokens_out), latency, payload.get("model") or profile.model, profile.id)


def put_profile(s: Session, workspace_id: str, *, name: str, preset: str, base_url: str, model: str, secret_ref: str | None,
                price_in: int = 0, price_out: int = 0, params: dict[str, Any] | None = None, is_default: bool = False,
                fallback_profile_id: str | None = None, environ: Mapping[str, str] = os.environ,
                resolver: Callable[[str], list[str]] | None = None) -> StudioLlmProfile:
    base = validate_endpoint(base_url, preset, environ, resolver)
    if secret_ref and not secret_ref.replace("_", "").isalnum():
        raise StudioError("INVALID_SECRET_REF", "secret_ref is an environment variable name, not a key.", 422)
    if secret_ref and secret_ref.lower().startswith(("sk-", "bearer")):
        raise StudioError("INVALID_SECRET_REF", "Do not store keys; reference an environment variable.", 422)
    now = d.now_iso()
    if is_default:
        for other in s.scalars(select(StudioLlmProfile).where(StudioLlmProfile.workspace_id == workspace_id, StudioLlmProfile.is_workspace_default == 1)):
            other.is_workspace_default = 0
    row = StudioLlmProfile(id=d.new_id(), workspace_id=workspace_id, name=name, preset=preset, base_url=base, model=model, secret_ref=secret_ref,
                           params_json=d.canonical_json(params or {}), price_in_fen_per_mtok=price_in, price_out_fen_per_mtok=price_out,
                           is_workspace_default=int(is_default), fallback_profile_id=fallback_profile_id, status="ACTIVE", created_at=now, updated_at=now)
    s.add(row)
    s.flush()
    return row


def profile_view(row: StudioLlmProfile, environ: Mapping[str, str] = os.environ) -> dict[str, Any]:
    return {"id": row.id, "name": row.name, "preset": row.preset, "base_url": row.base_url, "model": row.model,
            "secret_ref": row.secret_ref, "secret_configured": bool(row.secret_ref and environ.get(row.secret_ref)),
            "data_policy": row.data_policy, "is_workspace_default": bool(row.is_workspace_default),
            "price_in_fen_per_mtok": row.price_in_fen_per_mtok, "price_out_fen_per_mtok": row.price_out_fen_per_mtok}
