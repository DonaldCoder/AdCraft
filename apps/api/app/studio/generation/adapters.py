"""Provider ports: Image/Video Gateway Adapter contract and a configurable HTTP implementation.

The HTTP adapter speaks a generic asynchronous-job REST shape (submit -> task id -> query -> output URL). Provider specific
field names and paths are configured through environment variables; nothing is called unless a provider is configured."""

from __future__ import annotations

import base64
import ipaddress
import json
import os
import socket
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx

STATUS_RANK = {"QUEUED": 1, "RUNNING": 2, "SUCCEEDED": 3, "FAILED": 3, "CANCELLED": 3}
DEFAULT_STATUS_MAP = {
    "queued": "QUEUED", "pending": "QUEUED", "submitted": "QUEUED", "created": "QUEUED",
    "running": "RUNNING", "processing": "RUNNING", "in_progress": "RUNNING",
    "succeeded": "SUCCEEDED", "success": "SUCCEEDED", "completed": "SUCCEEDED", "done": "SUCCEEDED",
    "failed": "FAILED", "error": "FAILED", "cancelled": "CANCELLED", "canceled": "CANCELLED",
}


class AdapterTimeout(Exception):
    """The request may or may not have reached the provider."""


class ProviderNotConfigured(Exception):
    def __init__(self, provider_id: str, missing: list[str]) -> None:
        super().__init__(f"Provider {provider_id} is not configured: missing {', '.join(missing)}")
        self.provider_id, self.missing = provider_id, missing


@dataclass
class SubmitRequest:
    capability: dict[str, Any]
    prompt: str
    params: dict[str, Any]
    references: list[dict[str, Any]]  # {"role", "mime", "data": bytes}
    client_request_key: str


@dataclass
class SubmitResult:
    outcome: str  # ACCEPTED | REJECTED | NOT_SENT | UNCERTAIN
    provider_job_id: str | None = None
    provider_request_id: str | None = None
    error_code: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class TaskStatus:
    status: str
    raw_status: str = ""
    output_url: str | None = None
    cost_fen: int | None = None
    error_code: str | None = None


@dataclass
class LookupResult:
    state: str  # FOUND | NOT_FOUND | UNSUPPORTED
    provider_job_id: str | None = None


class ProviderAdapter(Protocol):
    provider_id: str

    def missing_config(self) -> list[str]: ...
    def submit(self, request: SubmitRequest) -> SubmitResult: ...
    def query(self, provider_job_id: str) -> TaskStatus: ...
    def lookup(self, client_request_key: str) -> LookupResult: ...
    def download(self, url: str, max_bytes: int) -> bytes: ...
    def cancel(self, provider_job_id: str) -> None: ...


def check_download_url(url: str, allowed_hosts: set[str], allow_http: bool = False) -> None:
    parts = urlparse(url)
    if parts.scheme not in ("https", "http") or (parts.scheme == "http" and not allow_http):
        raise ValueError("DOWNLOAD_URL_SCHEME")
    host = (parts.hostname or "").lower()
    if not host or host not in allowed_hosts:
        raise ValueError("DOWNLOAD_HOST_NOT_ALLOWED")
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        addresses = {ipaddress.ip_address(info[4][0]) for info in socket.getaddrinfo(host, None)}
    if not allow_http and any(a.is_private or a.is_loopback or a.is_link_local or a.is_reserved for a in addresses):
        raise ValueError("DOWNLOAD_PRIVATE_ADDRESS")


class HttpProviderAdapter:
    """Generic async-job REST adapter. Env prefix STUDIO_PROVIDER_<ID>_ (ID upper-cased, '-' -> '_')."""

    def __init__(self, provider_id: str, environ: Mapping[str, str] | None = None, transport: httpx.BaseTransport | None = None) -> None:
        self.provider_id = provider_id
        env = environ if environ is not None else os.environ
        prefix = "STUDIO_PROVIDER_" + provider_id.upper().replace("-", "_") + "_"

        def get(name: str, default: str = "") -> str:
            return env.get(prefix + name, default)

        self.base_url = get("BASE_URL").rstrip("/")
        self._api_key = get("API_KEY")
        self.submit_path = get("SUBMIT_PATH", "/v1/generations")
        self.task_path = get("TASK_PATH", "/v1/generations/{id}")
        self.lookup_path = get("LOOKUP_PATH", "")
        self.cancel_path = get("CANCEL_PATH", "")
        self.timeout = float(get("TIMEOUT_S", "30"))
        self.allow_http = get("ALLOW_HTTP", "0") == "1"
        host = (urlparse(self.base_url).hostname or "").lower()
        self.allowed_hosts = {h.strip().lower() for h in get("DOWNLOAD_HOSTS", host).split(",") if h.strip()}
        self.status_map = {**DEFAULT_STATUS_MAP, **json.loads(get("STATUS_MAP", "{}") or "{}")}
        self._client = httpx.Client(timeout=self.timeout, transport=transport)

    def missing_config(self) -> list[str]:
        prefix = "STUDIO_PROVIDER_" + self.provider_id.upper().replace("-", "_") + "_"
        return [prefix + n for n, v in (("BASE_URL", self.base_url), ("API_KEY", self._api_key)) if not v]

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json", **(extra or {})}

    def submit(self, request: SubmitRequest) -> SubmitResult:
        body = {
            "model": request.capability["model_id"], "model_version": request.capability.get("model_version") or None,
            "prompt": request.prompt, "params": request.params, "client_request_key": request.client_request_key,
            "references": [{"role": r["role"], "mime": r["mime"], "data_base64": base64.b64encode(r["data"]).decode()} for r in request.references],
        }
        try:
            response = self._client.post(self.base_url + self.submit_path, json=body,
                                         headers=self._headers({"Idempotency-Key": request.client_request_key}))
        except httpx.ConnectError:
            return SubmitResult("NOT_SENT", error_code="TRANSIENT_NETWORK")
        except httpx.HTTPError as error:
            raise AdapterTimeout(type(error).__name__) from error
        raw = _json(response)
        request_id = response.headers.get("x-request-id") or raw.get("request_id")
        if response.status_code in (200, 201, 202):
            job_id = raw.get("id") or raw.get("task_id")
            if not job_id:
                raise AdapterTimeout("accepted response carried no task id")
            return SubmitResult("ACCEPTED", provider_job_id=str(job_id), provider_request_id=request_id, raw={"status": raw.get("status")})
        if response.status_code == 429:
            return SubmitResult("NOT_SENT", error_code="RATE_LIMITED", raw={"retry_after": response.headers.get("retry-after")})
        if 400 <= response.status_code < 500 and response.status_code not in (408, 409, 425):
            code = "CONTENT_POLICY" if raw.get("code") == "content_policy" else "PROVIDER_REJECTED"
            return SubmitResult("REJECTED", provider_request_id=request_id, error_code=code, raw={"http": response.status_code})
        raise AdapterTimeout(f"HTTP {response.status_code}")

    def query(self, provider_job_id: str) -> TaskStatus:
        response = self._client.get(self.base_url + self.task_path.format(id=provider_job_id), headers=self._headers())
        response.raise_for_status()
        raw = _json(response)
        raw_status = str(raw.get("status", "")).lower()
        status = self.status_map.get(raw_status)
        if status is None:
            raise ValueError(f"Unmapped provider status {raw_status!r}")
        cost = raw.get("cost_fen")
        return TaskStatus(status, raw_status, raw.get("output_url") or (raw.get("output") or {}).get("url"),
                          int(cost) if cost is not None else None, raw.get("error_code"))

    def lookup(self, client_request_key: str) -> LookupResult:
        if not self.lookup_path:
            return LookupResult("UNSUPPORTED")
        response = self._client.get(self.base_url + self.lookup_path, params={"client_request_key": client_request_key}, headers=self._headers())
        if response.status_code == 404:
            return LookupResult("NOT_FOUND")
        response.raise_for_status()
        raw = _json(response)
        found = raw.get("id") or raw.get("task_id") or ((raw.get("data") or [{}])[0].get("id") if raw.get("data") else None)
        return LookupResult("FOUND", str(found)) if found else LookupResult("NOT_FOUND")

    def download(self, url: str, max_bytes: int) -> bytes:
        check_download_url(url, self.allowed_hosts, self.allow_http)
        data = bytearray()
        with self._client.stream("GET", url, follow_redirects=False) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > max_bytes:
                    raise ValueError("DOWNLOAD_TOO_LARGE")
        return bytes(data)

    def cancel(self, provider_job_id: str) -> None:
        if self.cancel_path:
            self._client.post(self.base_url + self.cancel_path.format(id=provider_job_id), headers=self._headers()).raise_for_status()


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        value = response.json()
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


OVERRIDES: dict[str, ProviderAdapter] = {}


def get_adapter(provider_id: str, environ: Mapping[str, str] | None = None) -> ProviderAdapter:
    if provider_id in OVERRIDES:
        return OVERRIDES[provider_id]
    if provider_id in ("adcraft-image", "adcraft-video"):
        from app.studio.adapters.provider_bridge import AdCraftBridgeAdapter

        return AdCraftBridgeAdapter(provider_id, environ)
    return HttpProviderAdapter(provider_id, environ)


def webhook_secret(provider_id: str, environ: Mapping[str, str] | None = None) -> str:
    env = environ if environ is not None else os.environ
    return env.get("STUDIO_PROVIDER_" + provider_id.upper().replace("-", "_") + "_WEBHOOK_SECRET", "")
