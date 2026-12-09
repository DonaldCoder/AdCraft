"""AdCraft Provider Bridge Adapter (Phase 7).

Bridges Studio's Provider Gateway (`ProviderAdapter` protocol) to AdCraft's
API Space settings (`get_settings()`) and `MediaProvider` (`MockMediaProvider`
or `RealMediaProvider`), without duplicating credentials or leaking API keys.

Supported provider_ids:
- `adcraft-image`: Image generation via AdCraft's configured image provider (or mock PNG in MEDIA_MODE=mock)
- `adcraft-video`: Video generation via AdCraft's configured video provider (or valid mock MP4 in MEDIA_MODE=mock)
"""

from __future__ import annotations

import base64
import io
import os
import tempfile
import threading
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw

from app.core.config import Settings, get_settings
from app.studio.generation.adapters import (
    AdapterTimeout,
    LookupResult,
    SubmitRequest,
    SubmitResult,
    TaskStatus,
)
from app.tools.media_provider_factory import build_media_provider

ADCRAFT_PROVIDER_IDS = ("adcraft-image", "adcraft-video")

DEFAULT_PILOT_IMAGE_PRICE_FEN = 30   # ¥0.30 / image
DEFAULT_PILOT_VIDEO_PRICE_FEN = 100  # ¥1.00 / second

# Minimal valid ISO BMFF / MP4 container header (ftyp + free box, 40 bytes) for mock video validation.
_MINIMAL_MP4_BYTES = (
    b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41"
    b"\x00\x00\x00\x10freeADCRAFT_MOCK"
)

_LOCK = threading.Lock()
_JOB_STORE: dict[str, dict[str, Any]] = {}


def _make_mock_png(prompt: str, aspect: str = "9:16") -> bytes:
    dims = {"9:16": (540, 960), "16:9": (960, 540), "1:1": (768, 768), "3:4": (600, 800), "4:3": (800, 600)}
    w, h = dims.get(aspect, (540, 960))
    img = Image.new("RGB", (w, h), color=(24, 30, 44))
    draw = ImageDraw.Draw(img)
    draw.rectangle([24, 24, w - 24, h - 24], outline=(99, 102, 241), width=4)
    draw.text((40, 48), "AdCraft Studio Mock Image", fill=(226, 232, 240))
    draw.text((40, 84), (prompt or "")[:64], fill=(148, 163, 184))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _resolve_settings(environ: Mapping[str, str] | None = None) -> Settings:
    if environ is not None and any(k in environ for k in ("MEDIA_MODE", "IMAGE_GENERATION_API_KEY", "VIDEO_GENERATION_API_KEY")):
        base = get_settings()
        return Settings(
            media_mode=environ.get("MEDIA_MODE", base.media_mode),
            image_generation_api_key=environ.get("IMAGE_GENERATION_API_KEY", base.image_generation_api_key or "") or None,
            image_generation_endpoint=environ.get("IMAGE_GENERATION_ENDPOINT", base.image_generation_endpoint or "") or None,
            image_generation_model=environ.get("IMAGE_GENERATION_MODEL", base.image_generation_model),
            video_generation_api_key=environ.get("VIDEO_GENERATION_API_KEY", base.video_generation_api_key or "") or None,
            video_generation_endpoint=environ.get("VIDEO_GENERATION_ENDPOINT", base.video_generation_endpoint or "") or None,
            video_generation_model=environ.get("VIDEO_GENERATION_MODEL", base.video_generation_model),
            media_data_dir=base.media_data_dir,
        )
    return get_settings()


def bridge_status(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return safe (no-secret) diagnostic status of AdCraft's API Space providers."""
    settings = _resolve_settings(environ)
    mode = (settings.media_mode or "mock").strip().lower()
    image_ready = mode == "mock" or bool(settings.image_generation_api_key)
    video_ready = mode == "mock" or bool(settings.video_generation_api_key)
    return {
        "media_mode": mode,
        "image": {
            "provider_id": "adcraft-image",
            "capability_code": "image.panel",
            "model_id": settings.image_generation_model,
            "configured": image_ready,
            "has_api_key": bool(settings.image_generation_api_key),
            "default_price_fen": DEFAULT_PILOT_IMAGE_PRICE_FEN,
            "price_unit": "PER_IMAGE",
        },
        "video": {
            "provider_id": "adcraft-video",
            "capability_code": "video.i2v",
            "model_id": settings.video_generation_model,
            "configured": video_ready,
            "has_api_key": bool(settings.video_generation_api_key),
            "default_price_fen": DEFAULT_PILOT_VIDEO_PRICE_FEN,
            "price_unit": "PER_SECOND",
        },
    }


def _extract_bytes_from_media_result(result: dict[str, Any], media_data_dir: Path) -> bytes | None:
    """Extract raw image/video bytes from an AdCraft MediaProvider return dict."""
    if not isinstance(result, dict):
        return None
    for key in ("file_path", "local_path", "output_path", "path"):
        val = result.get(key)
        if isinstance(val, str) and val:
            p = Path(val)
            if p.is_file():
                return p.read_bytes()
            candidate = media_data_dir / val.lstrip("/")
            if candidate.is_file():
                return candidate.read_bytes()
    b64 = result.get("image_base64") or result.get("data_base64")
    if isinstance(b64, str) and b64:
        return base64.b64decode(b64)
    assets = result.get("assets") or result.get("images")
    if isinstance(assets, list) and assets:
        first = assets[0]
        if isinstance(first, dict):
            return _extract_bytes_from_media_result(first, media_data_dir)
    return None


class AdCraftBridgeAdapter:
    """Studio ProviderAdapter backed by AdCraft's API Space MediaProvider."""

    def __init__(self, provider_id: str, environ: Mapping[str, str] | None = None) -> None:
        if provider_id not in ADCRAFT_PROVIDER_IDS:
            raise ValueError(f"Unsupported AdCraft bridge provider_id: {provider_id}")
        self.provider_id = provider_id
        self._environ = environ

    @property
    def _kind(self) -> str:
        return "IMAGE" if self.provider_id == "adcraft-image" else "VIDEO"

    def missing_config(self) -> list[str]:
        settings = _resolve_settings(self._environ)
        mode = (settings.media_mode or "mock").strip().lower()
        if mode == "mock":
            return []
        if self._kind == "IMAGE" and not settings.image_generation_api_key:
            return ["IMAGE_GENERATION_API_KEY (请在 AdCraft API Space 配置图片生成密钥)"]
        if self._kind == "VIDEO" and not settings.video_generation_api_key:
            return ["VIDEO_GENERATION_API_KEY (请在 AdCraft API Space 配置视频生成密钥)"]
        return []

    def submit(self, request: SubmitRequest) -> SubmitResult:
        settings = _resolve_settings(self._environ)
        mode = (settings.media_mode or "mock").strip().lower()
        job_id = f"{self.provider_id}-{uuid.uuid4().hex[:12]}"
        workflow_id = f"studio-{request.client_request_key[:16]}"

        if mode == "mock":
            aspect = str(request.params.get("aspect") or "9:16")
            payload = _make_mock_png(request.prompt, aspect) if self._kind == "IMAGE" else _MINIMAL_MP4_BYTES
            with _LOCK:
                _JOB_STORE[job_id] = {
                    "client_request_key": request.client_request_key,
                    "status": "SUCCEEDED",
                    "bytes": payload,
                    "remote_task_id": None,
                    "kind": self._kind,
                    "mode": "mock",
                }
            return SubmitResult("ACCEPTED", provider_job_id=job_id, provider_request_id=job_id, raw={"mode": "mock"})

        # Real mode via AdCraft MediaProvider
        provider = build_media_provider(settings)
        temp_paths: list[str] = []
        try:
            for ref in request.references:
                suffix = ".png" if "png" in str(ref.get("mime", "")) else ".jpg"
                fd, tmp = tempfile.mkstemp(prefix="studio_ref_", suffix=suffix)
                os.write(fd, ref["data"])
                os.close(fd)
                temp_paths.append(tmp)

            if self._kind == "IMAGE":
                req_dict = {
                    "prompt": request.prompt,
                    "slot_type": "panel",
                    "slot_id": request.client_request_key[:16],
                    "semantic_type": "panel",
                    "provider_model_id": request.capability.get("model_id") or settings.image_generation_model,
                    "aspect_ratio": request.params.get("aspect") or "9:16",
                    "reference_assets": [{"path": p, "role": r.get("role", "reference")} for p, r in zip(temp_paths, request.references)],
                }
                res = provider.generate_v2_canonical_image(req_dict, workflow_id=workflow_id)
                data = _extract_bytes_from_media_result(res, settings.media_data_dir)
                url = res.get("url") or res.get("image_url")
                if data is None and isinstance(url, str) and url.startswith(("https://", "http://")):
                    data = httpx.get(url, timeout=60.0).content
                if data is None:
                    return SubmitResult("REJECTED", error_code="PROVIDER_EMPTY_OUTPUT", raw={"keys": sorted(res.keys())})
                with _LOCK:
                    _JOB_STORE[job_id] = {
                        "client_request_key": request.client_request_key,
                        "status": "SUCCEEDED",
                        "bytes": data,
                        "remote_task_id": None,
                        "kind": "IMAGE",
                        "mode": "real",
                    }
                return SubmitResult("ACCEPTED", provider_job_id=job_id, provider_request_id=job_id, raw={"mode": "real"})

            # Real VIDEO via AdCraft storyboard video endpoint
            duration_s = max(1, int(round(int(request.params.get("duration_ms") or 3000) / 1000)))
            video_prompt = {
                "prompt": request.prompt,
                "aspect_ratio": request.params.get("aspect") or "9:16",
                "duration_seconds": duration_s,
                "resolution": settings.video_generation_resolution,
                "reference_images": temp_paths,
            }
            res = provider.generate_storyboard_video(video_prompt, workflow_id=workflow_id)
            remote_id = res.get("provider_task_id") or res.get("task_id") or res.get("id")
            data = _extract_bytes_from_media_result(res, settings.media_data_dir)
            with _LOCK:
                _JOB_STORE[job_id] = {
                    "client_request_key": request.client_request_key,
                    "status": "SUCCEEDED" if data is not None else "RUNNING",
                    "bytes": data,
                    "remote_task_id": str(remote_id) if remote_id else None,
                    "kind": "VIDEO",
                    "mode": "real",
                }
            return SubmitResult("ACCEPTED", provider_job_id=job_id, provider_request_id=str(remote_id or job_id), raw={"mode": "real"})
        except httpx.HTTPError as exc:
            raise AdapterTimeout(type(exc).__name__) from exc
        except Exception as exc:
            return SubmitResult("REJECTED", error_code="ADCRAFT_PROVIDER_ERROR", raw={"message": str(exc)[:240]})
        finally:
            for p in temp_paths:
                try:
                    os.unlink(p)
                except OSError:
                    pass

    def query(self, provider_job_id: str) -> TaskStatus:
        with _LOCK:
            entry = _JOB_STORE.get(provider_job_id)
        if entry is None:
            return TaskStatus("FAILED", "not_found", error_code="BRIDGE_JOB_NOT_FOUND")
        if entry["status"] == "SUCCEEDED" and entry.get("bytes") is not None:
            return TaskStatus("SUCCEEDED", "succeeded", output_url=f"adcraft-bridge://{provider_job_id}")
        if entry["status"] == "CANCELLED":
            return TaskStatus("CANCELLED", "cancelled")

        # Poll remote Seedance/video task if running in real mode
        remote_id = entry.get("remote_task_id")
        if remote_id and entry["mode"] == "real":
            settings = _resolve_settings(self._environ)
            provider = build_media_provider(settings)
            if hasattr(provider, "retrieve_video_generation_task"):
                raw = provider.retrieve_video_generation_task(remote_id)
                st = str(raw.get("status") or "").lower()
                if st in ("succeeded", "completed", "done"):
                    video_url = raw.get("video_url") or (raw.get("content") or {}).get("video_url") or raw.get("output_url")
                    if isinstance(video_url, str) and video_url.startswith(("https://", "http://")):
                        video_bytes = httpx.get(video_url, timeout=120.0).content
                        with _LOCK:
                            entry["bytes"] = video_bytes
                            entry["status"] = "SUCCEEDED"
                        return TaskStatus("SUCCEEDED", st, output_url=f"adcraft-bridge://{provider_job_id}")
                if st in ("failed", "error"):
                    with _LOCK:
                        entry["status"] = "FAILED"
                    return TaskStatus("FAILED", st, error_code="PROVIDER_FAILED")
                return TaskStatus("RUNNING", st or "running")
        return TaskStatus("RUNNING", "running")

    def lookup(self, client_request_key: str) -> LookupResult:
        with _LOCK:
            for jid, entry in _JOB_STORE.items():
                if entry.get("client_request_key") == client_request_key:
                    return LookupResult("FOUND", jid)
        return LookupResult("NOT_FOUND")

    def download(self, url: str, max_bytes: int) -> bytes:
        if not url.startswith("adcraft-bridge://"):
            raise ValueError("DOWNLOAD_URL_SCHEME")
        job_id = url.removeprefix("adcraft-bridge://")
        with _LOCK:
            entry = _JOB_STORE.get(job_id)
        if entry is None or entry.get("bytes") is None:
            raise ValueError("BRIDGE_OUTPUT_MISSING")
        data: bytes = entry["bytes"]
        if len(data) > max_bytes:
            raise ValueError("DOWNLOAD_TOO_LARGE")
        return data

    def cancel(self, provider_job_id: str) -> None:
        with _LOCK:
            entry = _JOB_STORE.get(provider_job_id)
            if entry is not None and entry["status"] not in ("SUCCEEDED", "FAILED"):
                entry["status"] = "CANCELLED"
