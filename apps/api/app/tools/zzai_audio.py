"""ZZAI audio / BGM generation adapter (https://api.seedance.nz/v1/audio/generations)."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import httpx

from app.core.config import Settings
from app.services.zzai_native_adapter import _validate_public_media_url
from app.tools.media_provider_protocol import MediaApiError, MediaConfigurationError

logger = logging.getLogger(__name__)

ZZAI_AUDIO_ENDPOINT = "https://api.seedance.nz/v1/audio/generations"
ZZAI_MUREKA_BGM_MAX_PROMPT_CHARS = 1024
MAX_REDIRECTS = 5

_MIME_TO_EXT = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/flac": ".flac",
}

_SUBMITTED_STATUSES = {
    "NOT_START",
    "SUBMITTED",
    "QUEUED",
    "PENDING",
    "IN_PROGRESS",
    "RUNNING",
    "PROCESSING",
}
_FAILED_STATUSES = {"FAILURE", "FAILED", "ERROR", "CANCELLED", "CANCELED"}
_SUCCEEDED_STATUSES = {"SUCCESS", "SUCCEEDED", "COMPLETED"}


def validate_zzai_bgm_settings(settings: Settings) -> tuple[str, str]:
    api_key = (settings.zzai_api_key or "").strip()
    if not api_key:
        raise MediaConfigurationError("ZZAI audio provider requires ZZAI_API_KEY.")
    endpoint = (
        settings.zzai_audio_endpoint
        or settings.bgm_endpoint
        or ZZAI_AUDIO_ENDPOINT
    ).strip().rstrip("/")
    if endpoint != ZZAI_AUDIO_ENDPOINT:
        raise MediaConfigurationError(
            f"ZZAI audio endpoint must be {ZZAI_AUDIO_ENDPOINT}."
        )
    return api_key, endpoint


def _truncate_prompt(prompt: str, max_chars: int) -> str:
    clean = prompt.strip()
    if len(clean) <= max_chars:
        return clean
    clipped = clean[:max_chars].rstrip()
    for sep in ("\n", ". ", "。", "; ", ", ", " "):
        idx = clipped.rfind(sep)
        if idx >= max_chars // 2:
            return clipped[: idx + (1 if sep in {".", "。"} else 0)].strip()
    return clipped


def build_zzai_audio_payload(prompt: str, model_id: str) -> dict[str, Any]:
    clean_model = model_id.removeprefix("zzai:").strip() or "mureka-v9-bgm"
    clean_prompt = prompt.strip()
    if clean_model == "mureka-v9.5-instrumental":
        return {
            "model": "mureka-v9.5-instrumental",
            "prompt": _truncate_prompt(clean_prompt, ZZAI_MUREKA_BGM_MAX_PROMPT_CHARS),
        }
    if clean_model == "doubao-seed-audio-1.5":
        return {
            "model": "doubao-seed-audio-1.5",
            "prompt": _truncate_prompt(clean_prompt, 5000),
            "metadata": {"format": "mp3", "sample_rate": "24000"},
        }
    return {
        "model": "mureka-v9-bgm",
        "prompt": _truncate_prompt(clean_prompt, ZZAI_MUREKA_BGM_MAX_PROMPT_CHARS),
        "metadata": {"n": 1, "stream": False},
    }


def _looks_like_non_audio(payload: bytes, content_type: str) -> bool:
    if not payload:
        return True
    ct = content_type.lower()
    if any(token in ct for token in ("text/html", "application/json", "text/xml", "application/xml")):
        return True
    head = payload[:64].lstrip().lower()
    if head.startswith((b"<!doctype", b"<html", b"<xml", b"<?xml", b"{", b"[")):
        return True
    return False


def _extract_audio_url(body: Mapping[str, Any]) -> str | None:
    data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
    nested_data = data.get("data") if isinstance(data.get("data"), Mapping) else {}
    nested_content = nested_data.get("content") if isinstance(nested_data.get("content"), Mapping) else {}
    top_content = body.get("content") if isinstance(body.get("content"), Mapping) else {}
    candidates: list[Any] = [
        data.get("result_url"),
        nested_content.get("audio_url"),
        top_content.get("audio_url"),
        body.get("result_url"),
    ]
    audio_urls = body.get("audio_urls") or data.get("audio_urls")
    if isinstance(audio_urls, list) and audio_urls:
        candidates.append(audio_urls[0])
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return None


class ZZaiAudioAdapter:
    """BGM and audio generation adapter backed by ZZAI /v1/audio/generations."""

    def __init__(
        self,
        settings: Settings,
        data_dir: Path,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 60.0,
    ) -> None:
        self._settings = settings
        self._data_dir = data_dir
        self._transport = transport
        self._timeout = timeout

    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=self._timeout,
            follow_redirects=False,
            headers={"User-Agent": "AdCraft/1.0"},
            transport=self._transport,
        )

    def generate_bgm_audio(
        self,
        bgm_plan: dict[str, Any],
        workflow_id: str,
        *,
        model_id: str | None = None,
    ) -> dict[str, Any]:
        api_key, endpoint = validate_zzai_bgm_settings(self._settings)
        prompt = str(
            bgm_plan.get("prompt")
            or bgm_plan.get("description")
            or bgm_plan.get("mood")
            or "Cinematic commercial background music"
        ).strip()
        resolved_model = model_id or str(
            bgm_plan.get("model_id") or self._settings.bgm_model or "mureka-v9-bgm"
        )
        payload = build_zzai_audio_payload(prompt, resolved_model)

        with self._client() as client:
            try:
                response = client.post(
                    endpoint,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Idempotency-Key": str(uuid4()),
                    },
                    json=payload,
                )
            except httpx.HTTPError as exc:
                raise MediaApiError(f"ZZAI audio submit failed: {exc}", retryable=False) from exc

        if response.status_code >= 400:
            snippet = response.text[:500]
            logger.warning(
                "ZZAI audio submit rejected (%s) for model=%s: %s",
                response.status_code,
                payload["model"],
                snippet,
            )
            raise MediaApiError(
                f"ZZAI audio submit rejected ({response.status_code}): {snippet[:300]}",
                status_code=response.status_code,
                retryable=False,
                metadata={
                    "http_status": response.status_code,
                    "response_text": snippet,
                    "payload": {"model": payload["model"]},
                },
            )
        body = response.json()
        data = body.get("data") if isinstance(body, Mapping) and isinstance(body.get("data"), Mapping) else {}
        task_id = (
            body.get("task_id")
            or body.get("id")
            or data.get("task_id")
            or data.get("id")
            if isinstance(body, Mapping)
            else None
        )
        if not isinstance(task_id, str) or not task_id.strip():
            raise MediaApiError("ZZAI audio submit did not return a task_id.", retryable=False)
        return {
            "provider": "zzai",
            "model_id": payload["model"],
            "remote_task_id": task_id.strip(),
            "status": "submitted",
            "workflow_id": workflow_id,
            "provider_payload": {"model": payload["model"]},
        }

    def retrieve_bgm_audio_task(
        self,
        remote_task_id: str,
        *,
        workflow_id: str,
        provider_payload: dict[str, Any],
        download_media: bool = True,
    ) -> dict[str, Any]:
        del provider_payload
        api_key, endpoint = validate_zzai_bgm_settings(self._settings)
        with self._client() as client:
            try:
                response = client.get(
                    f"{endpoint}/{remote_task_id}",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
            except httpx.HTTPError as exc:
                raise MediaApiError(f"ZZAI audio poll failed: {exc}", retryable=True) from exc

        if response.status_code >= 400:
            raise MediaApiError(
                f"ZZAI audio poll rejected ({response.status_code}).",
                status_code=response.status_code,
                retryable=response.status_code in {429, 500, 502, 503, 504},
            )
        body = response.json()
        if not isinstance(body, Mapping):
            raise MediaApiError("ZZAI audio poll returned invalid JSON.", retryable=True)
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        raw_status = str(body.get("status") or data.get("status") or "RUNNING").strip().upper()
        if raw_status in _SUBMITTED_STATUSES:
            return {"status": "submitted", "remote_task_id": remote_task_id}
        if raw_status in _FAILED_STATUSES:
            err = body.get("error") or data.get("error") or "ZZAI audio generation failed."
            return {
                "status": "failed",
                "remote_task_id": remote_task_id,
                "error_message": str(err),
            }
        if raw_status not in _SUCCEEDED_STATUSES:
            return {"status": "submitted", "remote_task_id": remote_task_id}

        audio_url = _extract_audio_url(body)
        if not audio_url:
            raise MediaApiError("ZZAI audio task succeeded without an audio URL.", retryable=False)
        if not download_media:
            return {
                "status": "succeeded",
                "remote_task_id": remote_task_id,
                "remote_url": audio_url,
            }
        local_path, mime_type = self._download_audio(
            audio_url,
            workflow_id=workflow_id,
            task_id=remote_task_id,
        )
        try:
            rel_path = str(local_path.resolve().relative_to(self._data_dir.resolve()))
        except ValueError:
            rel_path = str(local_path)
        return {
            "status": "succeeded",
            "remote_task_id": remote_task_id,
            "local_path": rel_path,
            "file_path": rel_path,
            "local_file_path": rel_path,
            "mime_type": mime_type,
            "remote_url": audio_url,
        }

    def _download_audio(
        self,
        url: str,
        *,
        workflow_id: str,
        task_id: str,
    ) -> tuple[Path, str]:
        current = _validate_public_media_url(url)
        max_bytes = int(getattr(self._settings, "bgm_download_max_bytes", 50 * 1024 * 1024) or 50 * 1024 * 1024)
        with self._client() as client:
            for _ in range(MAX_REDIRECTS + 1):
                with client.stream("GET", current) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            raise MediaApiError("Redirect missing Location header.", retryable=False)
                        current = _validate_public_media_url(urljoin(current, location))
                        continue
                    if response.status_code >= 400:
                        raise MediaApiError(
                            f"ZZAI audio download failed ({response.status_code}).",
                            status_code=response.status_code,
                            retryable=response.status_code in {429, 500, 502, 503, 504},
                        )
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        total += len(chunk)
                        if total > max_bytes:
                            raise MediaApiError("ZZAI audio exceeds download byte limit.", retryable=False)
                        chunks.append(chunk)
                    payload = b"".join(chunks)
                    content_type = (
                        (response.headers.get("content-type") or "audio/mpeg")
                        .split(";", 1)[0]
                        .strip()
                        .lower()
                    )
                    if _looks_like_non_audio(payload, content_type):
                        raise MediaApiError(
                            "ZZAI audio download returned non-audio content.",
                            retryable=False,
                        )
                    ext = _MIME_TO_EXT.get(content_type)
                    if not ext:
                        suffix = Path(urlsplit(current).path).suffix.lower()
                        ext = suffix if suffix in set(_MIME_TO_EXT.values()) else ".mp3"
                    out_dir = self._data_dir / "assets" / "provider-output" / workflow_id
                    out_dir.mkdir(parents=True, exist_ok=True)
                    out_path = out_dir / f"{task_id}{ext}"
                    out_path.write_bytes(payload)
                    return out_path, content_type or "audio/mpeg"
        raise MediaApiError("ZZAI audio download exceeded maximum redirects.", retryable=False)
