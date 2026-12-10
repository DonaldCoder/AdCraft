"""ZZAI video generation HTTP client (https://api.seedance.nz/v1/videos)."""

from __future__ import annotations

import base64
from collections.abc import Mapping
import logging
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from app.core.config import Settings
from app.tools.media_provider_protocol import MediaApiError, MediaConfigurationError

logger = logging.getLogger(__name__)

ZZAI_VIDEO_ENDPOINT = "https://api.seedance.nz/v1/videos"
ZZAI_FILES_UPLOAD_ENDPOINT = "https://api.seedance.nz/v1/files/upload"
ZZAI_MAX_UPLOAD_BYTES = 30 * 1024 * 1024
ZZAI_VIDEO_MAX_PROMPT_CHARS = 20_000
_ALLOWED_IMAGE_MIMES = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
}

_STATUS_MAP = {
    "queued": "queued",
    "pending": "queued",
    "submitted": "queued",
    "in_progress": "running",
    "running": "running",
    "completed": "succeeded",
    "succeeded": "succeeded",
    "failed": "failed",
    "error": "failed",
    "cancelled": "failed",
}


def validate_zzai_video_settings(settings: Settings) -> tuple[str, str]:
    api_key = (settings.zzai_api_key or "").strip()
    if not api_key:
        raise MediaConfigurationError("ZZAI video provider requires ZZAI_API_KEY.")
    endpoint = (settings.zzai_video_endpoint or ZZAI_VIDEO_ENDPOINT).strip().rstrip("/")
    if endpoint != ZZAI_VIDEO_ENDPOINT:
        raise MediaConfigurationError(
            f"ZZAI_VIDEO_ENDPOINT must be {ZZAI_VIDEO_ENDPOINT}."
        )
    return api_key, endpoint


def _decode_data_url(data_url: str) -> tuple[bytes, str, str]:
    if not data_url.startswith("data:") or ";base64," not in data_url:
        raise MediaApiError(
            "ZZAI only accepts base64 PNG, JPEG, or WebP data URLs.",
            retryable=False,
        )
    header, encoded = data_url.split(";base64,", 1)
    mime_type = header[5:].strip().lower()
    if mime_type not in _ALLOWED_IMAGE_MIMES:
        raise MediaApiError(
            f"Unsupported reference image MIME type for ZZAI: {mime_type}.",
            retryable=False,
        )
    try:
        raw = base64.b64decode(encoded, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise MediaApiError("Invalid base64 reference image payload.", retryable=False) from exc
    if not raw or len(raw) > ZZAI_MAX_UPLOAD_BYTES:
        raise MediaApiError(
            f"ZZAI reference image must be between 1 byte and {ZZAI_MAX_UPLOAD_BYTES} bytes.",
            retryable=False,
        )
    return raw, mime_type, _ALLOWED_IMAGE_MIMES[mime_type]


def _validate_reference_http_url(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise MediaApiError("ZZAI reference URL must be an HTTP(S) URL.", retryable=False)
    if parsed.username or parsed.password:
        raise MediaApiError("ZZAI reference URL must not contain credentials.", retryable=False)
    return url


def _normalize_zzai_status(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    return _STATUS_MAP.get(text, "running")


def _fit_zzai_video_prompt(prompt: str, max_chars: int = ZZAI_VIDEO_MAX_PROMPT_CHARS) -> str:
    clean = prompt.strip()
    if len(clean) <= max_chars:
        return clean
    # Drop duplicated "Structured role content:" section first while preserving
    # Creative prompt, reference semantics, and target output style.
    marker = "\nStructured role content:\n"
    if marker in clean:
        head, tail = clean.split(marker, 1)
        for next_marker in (
            "\nVideo reference-use semantics:\n",
            "\nAuthoritative bound reference identities:\n",
            "\nExplicit references:\n",
            "\nAuthoritative target output style",
        ):
            idx = tail.find(next_marker)
            if idx != -1:
                candidate = f"{head.rstrip()}\n{tail[idx:].lstrip()}"
                if len(candidate) <= max_chars:
                    return candidate
                clean = candidate
                break
    if len(clean) <= max_chars:
        return clean
    clipped = clean[:max_chars].rstrip()
    for sep in ("\n\n", "\n", ". ", "。", "; ", " "):
        idx = clipped.rfind(sep)
        if idx >= max_chars // 2:
            return clipped[: idx + (1 if sep in {".", "。"} else 0)].strip()
    return clipped


class ZZaiVideoClient:
    """Thin HTTP client for ZZAI Seedance 2.0 Mini video tasks."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 60.0,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._timeout = timeout

    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=self._timeout,
            follow_redirects=False,
            headers={"User-Agent": "AdCraft/1.0"},
            transport=self._transport,
        )

    def _upload_data_url(self, client: httpx.Client, api_key: str, data_url: str) -> str:
        raw, mime_type, ext = _decode_data_url(data_url)
        try:
            response = client.post(
                ZZAI_FILES_UPLOAD_ENDPOINT,
                headers={"Authorization": f"Bearer {api_key}"},
                files={"file": (f"reference.{ext}", raw, mime_type)},
            )
        except httpx.HTTPError as exc:
            raise MediaApiError(
                f"ZZAI file upload failed: {exc}",
                retryable=False,
            ) from exc
        if response.status_code >= 400:
            raise MediaApiError(
                f"ZZAI file upload rejected ({response.status_code}).",
                status_code=response.status_code,
                retryable=False,
            )
        body = response.json()
        url = (
            body.get("url")
            or (body.get("data") or {}).get("url")
            if isinstance(body, Mapping)
            else None
        )
        if not isinstance(url, str) or not url.strip():
            raise MediaApiError("ZZAI file upload did not return a URL.", retryable=False)
        return _validate_reference_http_url(url.strip())

    def submit(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        api_key, endpoint = validate_zzai_video_settings(self._settings)
        raw_content = payload.get("content") or []
        prompt_parts: list[str] = []
        references: list[dict[str, Any]] = []

        with self._client() as client:
            for item in raw_content:
                if not isinstance(item, Mapping):
                    continue
                item_type = str(item.get("type") or "")
                if item_type == "text":
                    text = str(item.get("text") or "").strip()
                    if text:
                        prompt_parts.append(text)
                elif item_type == "image_url":
                    img = item.get("image_url")
                    raw_url = img.get("url") if isinstance(img, Mapping) else None
                    if not isinstance(raw_url, str) or not raw_url.strip():
                        continue
                    url = raw_url.strip()
                    if url.startswith("data:"):
                        uploaded = self._upload_data_url(client, api_key, url)
                    else:
                        uploaded = _validate_reference_http_url(url)
                    references.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": uploaded},
                            "role": str(item.get("role") or "reference_image"),
                        }
                    )

            prompt = "\n".join(prompt_parts).strip() or str(payload.get("prompt") or "").strip()
            if not prompt:
                raise MediaApiError("ZZAI video submission requires a non-empty prompt.", retryable=False)
            prompt = _fit_zzai_video_prompt(prompt)

            base_model = str(payload.get("model") or "seedance-2.0-mini-t2v").strip()
            if base_model.endswith("-t2v") or base_model.endswith("-multi"):
                stem = base_model.rsplit("-", 1)[0]
            else:
                stem = base_model
            model = f"{stem}-multi" if references else f"{stem}-t2v"

            seconds_val = payload.get("duration") or payload.get("duration_seconds") or 5
            try:
                seconds_int = max(4, min(15, int(seconds_val)))
            except (TypeError, ValueError):
                seconds_int = 5

            metadata: dict[str, Any] = {
                "resolution": str(payload.get("resolution") or "480p"),
                "ratio": str(payload.get("ratio") or payload.get("aspect_ratio") or "16:9"),
                "generate_audio": bool(payload.get("generate_audio", False)),
            }
            if references:
                metadata["content"] = references

            wire_body: dict[str, Any] = {
                "model": model,
                "prompt": prompt,
                "seconds": str(seconds_int),
                "metadata": metadata,
                "enhance_prompt": False,
            }

            try:
                response = client.post(
                    endpoint,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Idempotency-Key": str(uuid4()),
                    },
                    json=wire_body,
                )
            except httpx.HTTPError as exc:
                # Never auto-retry paid POST submissions after a network timeout.
                raise MediaApiError(
                    f"ZZAI video submit failed: {exc}",
                    retryable=False,
                ) from exc

            if response.status_code >= 400:
                snippet = response.text[:500]
                logger.warning(
                    "ZZAI video submit rejected (%s) for model=%s: %s",
                    response.status_code,
                    model,
                    snippet,
                )
                raise MediaApiError(
                    f"ZZAI video submit rejected ({response.status_code}): {snippet[:300]}",
                    status_code=response.status_code,
                    retryable=False,
                    metadata={
                        "http_status": response.status_code,
                        "response_text": snippet,
                        "payload": {"model": model},
                    },
                )
            body = response.json()

        task_id = (
            body.get("id")
            or body.get("task_id")
            or (body.get("data") or {}).get("id")
            or (body.get("data") or {}).get("task_id")
            if isinstance(body, Mapping)
            else None
        )
        if not isinstance(task_id, str) or not task_id.strip():
            raise MediaApiError("ZZAI video submit did not return a task ID.", retryable=False)
        return {
            "task_id": task_id.strip(),
            "provider_task_id": task_id.strip(),
            "request_id": str(body.get("request_id") or "") if isinstance(body, Mapping) else "",
        }

    def poll(self, task_id: str) -> dict[str, Any]:
        api_key, endpoint = validate_zzai_video_settings(self._settings)
        with self._client() as client:
            try:
                response = client.get(
                    f"{endpoint}/{task_id}",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
            except httpx.HTTPError as exc:
                raise MediaApiError(f"ZZAI video poll failed: {exc}", retryable=True) from exc

        if response.status_code >= 400:
            raise MediaApiError(
                f"ZZAI video poll rejected ({response.status_code}).",
                status_code=response.status_code,
                retryable=response.status_code in {429, 500, 502, 503, 504},
            )
        body = response.json()
        if not isinstance(body, Mapping):
            raise MediaApiError("ZZAI video poll returned invalid JSON.", retryable=True)
        raw_status = body.get("status") or (body.get("data") or {}).get("status")
        status = _normalize_zzai_status(raw_status)
        metadata = body.get("metadata") if isinstance(body.get("metadata"), Mapping) else {}
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        video_url = (
            metadata.get("url")
            or body.get("url")
            or (data.get("metadata") or {}).get("url")
            or data.get("url")
        )
        error_obj = body.get("error") or data.get("error")
        error_msg = None
        if isinstance(error_obj, Mapping):
            error_msg = str(error_obj.get("message") or error_obj.get("code") or "")
        elif isinstance(error_obj, str) and error_obj.strip():
            error_msg = error_obj.strip()
        return {
            "task_id": task_id,
            "status": status,
            "content": {"video_url": video_url} if isinstance(video_url, str) and video_url else {},
            "error_message": error_msg,
        }
