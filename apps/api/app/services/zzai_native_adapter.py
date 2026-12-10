"""Native Agent Canvas video adapter for ZZAI Seedance 2.0 Mini."""

from __future__ import annotations

import base64
from collections.abc import Mapping
import ipaddress
import socket
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.config import Settings
from app.schemas.provider_models import ProviderAdapterProfileV1
from app.services.provider_native_adapters import (
    CanonicalProviderReference,
    CanonicalProviderRequest,
    NativeProviderTransport,
    ProviderArtifact,
    ProviderNativeAdapter,
    ProviderStatus,
)
from app.tools.media_provider_protocol import MediaApiError
from app.tools.zzai_video import ZZaiVideoClient

MAX_ZZAI_VIDEO_DOWNLOAD_BYTES = 250 * 1024 * 1024
MAX_REDIRECTS = 5


def _validate_public_media_url(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise MediaApiError("Media download URL must use http or https.", retryable=False)
    if parsed.username or parsed.password:
        raise MediaApiError("Media download URL must not contain userinfo.", retryable=False)
    host = parsed.hostname.strip().lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise MediaApiError("Media download URL must not target localhost.", retryable=False)
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            raise MediaApiError("Media download URL targets a non-public IP.", retryable=False)
        return url
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except OSError:
        return url
    for _family, _type, _proto, _canon, sockaddr in infos:
        try:
            ip = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        if not ip.is_global:
            raise MediaApiError("Media download URL resolved to a non-public IP.", retryable=False)
    return url


class ZZaiNativeTransport(NativeProviderTransport):
    """Transport delegating submit/poll to ZZaiVideoClient and SSRF-safe media download."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client = ZZaiVideoClient(settings, transport=http_transport)
        self._http_transport = http_transport

    def submit(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        return self._client.submit(payload)

    def poll(self, provider_task_id: str) -> Mapping[str, Any]:
        polled = self._client.poll(provider_task_id)
        content = polled.get("content") if isinstance(polled.get("content"), Mapping) else {}
        video_url = content.get("video_url")
        result: dict[str, Any] = {
            "status": str(polled.get("status") or "running"),
        }
        if isinstance(video_url, str) and video_url.strip():
            result["url"] = video_url.strip()
        if polled.get("error_message"):
            result["message"] = str(polled["error_message"])
        return result

    def download(self, url: str) -> Mapping[str, Any]:
        current = _validate_public_media_url(url)
        with httpx.Client(
            timeout=120.0,
            follow_redirects=False,
            transport=self._http_transport,
        ) as client:
            for _ in range(MAX_REDIRECTS + 1):
                # Never send ZZAI_API_KEY to CDN download hosts.
                with client.stream("GET", current) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            raise MediaApiError("Redirect response missing Location header.", retryable=False)
                        current = _validate_public_media_url(urljoin(current, location))
                        continue
                    if response.status_code >= 400:
                        raise MediaApiError(
                            f"ZZAI media download failed ({response.status_code}).",
                            status_code=response.status_code,
                            retryable=response.status_code in {429, 500, 502, 503, 504},
                        )
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        total += len(chunk)
                        if total > MAX_ZZAI_VIDEO_DOWNLOAD_BYTES:
                            raise MediaApiError(
                                "ZZAI downloaded video exceeds 250 MiB limit.",
                                retryable=False,
                            )
                        chunks.append(chunk)
                    raw = b"".join(chunks)
                    mime = (
                        (response.headers.get("content-type") or "video/mp4")
                        .split(";", 1)[0]
                        .strip()
                        or "video/mp4"
                    )
                    b64_video = base64.b64encode(raw).decode("ascii")
                    return {
                        "value": b64_video,
                        "mime_type": mime,
                        "media_type": "video",
                    }
        raise MediaApiError("ZZAI media download exceeded maximum redirects.", retryable=False)


class ZZaiNativeAdapter(ProviderNativeAdapter):
    """Native Agent Canvas adapter for ZZAI Seedance 2.0 Mini video generation."""

    def __init__(
        self,
        profile: ProviderAdapterProfileV1,
        *,
        settings: Settings | None = None,
        transport: NativeProviderTransport | None = None,
    ) -> None:
        self.profile = profile
        resolved_transport = transport or (
            ZZaiNativeTransport(settings) if settings is not None else None
        )
        super().__init__(transport=resolved_transport)

    def _validate_parameters(self, parameters: Mapping[str, Any]) -> tuple[str, ...]:
        errors: list[str] = []
        if "generate_audio" in parameters and not isinstance(parameters["generate_audio"], bool):
            errors.append("provider_parameter_invalid")
        duration = parameters.get("duration_seconds")
        if duration is not None:
            if isinstance(duration, bool) or not isinstance(duration, (int, float)):
                errors.append("provider_parameter_invalid")
            elif isinstance(duration, float) and not duration.is_integer():
                errors.append("provider_parameter_invalid")
        return tuple(errors)

    def _validate_references(
        self,
        references: tuple[CanonicalProviderReference, ...],
    ) -> tuple[str, ...]:
        errors: list[str] = []
        for ref in references:
            if ref.input_type not in {"data_url", "image_url"}:
                errors.append("reference_delivery_mode_unsupported")
            elif ref.input_type == "data_url" and not ref.value.startswith("data:image/"):
                errors.append("reference_value_invalid")
            elif ref.input_type == "image_url" and not ref.value.startswith(("http://", "https://")):
                errors.append("reference_value_invalid")
        return tuple(errors)

    def _compile_payload(self, request: CanonicalProviderRequest) -> dict[str, Any]:
        params = dict(request.parameters)
        duration_raw = params.get("duration_seconds", 5)
        duration_int = int(duration_raw) if isinstance(duration_raw, (int, float)) else 5
        content: list[dict[str, Any]] = [{"type": "text", "text": request.prompt.strip()}]
        for ref in request.references:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": ref.value},
                    "role": "reference_image",
                }
            )
        return {
            "model": request.provider_model_id,
            "content": content,
            "duration": duration_int,
            "resolution": str(params.get("resolution") or "480p"),
            "ratio": str(params.get("aspect_ratio") or "16:9"),
            "generate_audio": bool(params.get("generate_audio", False)),
        }

    def download(self, status: ProviderStatus) -> ProviderArtifact:
        transport = self._require_transport()
        raw_url = status.raw.get("url") or status.raw.get("download_url")
        if not isinstance(raw_url, str) or not raw_url.strip():
            raise ValueError("provider_response_contract_invalid")
        response = transport.download(raw_url.strip())
        if not isinstance(response, Mapping):
            raise ValueError("provider_response_contract_invalid")
        artifact_value = response.get("value")
        if not isinstance(artifact_value, str) or not artifact_value.strip():
            raise ValueError("provider_response_contract_invalid")
        mime_type = str(response.get("mime_type") or "video/mp4")
        return ProviderArtifact(
            media_type=self._media_type,
            value=artifact_value,
            provider_task_id=status.provider_task_id,
            request_fingerprint=status.request_fingerprint,
            raw={"mime_type": mime_type, "media_type": self._media_type},
        )
