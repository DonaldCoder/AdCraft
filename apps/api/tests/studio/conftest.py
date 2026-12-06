"""Shared fixtures: a real app with real SQLite persistence and synthetic (generated) PNG test files."""

from __future__ import annotations

import struct
import zlib
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.persistence_bootstrap import PersistenceBootstrapService


def make_png(width: int = 8, height: int = 8, seed: int = 0, alpha: bool = False) -> bytes:
    """Synthetic test image; every distinct seed gives distinct bytes (and hash)."""

    channels = 4 if alpha else 3
    raw = b"".join(b"\x00" + bytes(((x * 7 + y * 13 + seed) % 256) for x in range(width) for _ in range(channels)) for y in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 6 if alpha else 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class Studio:
    """Thin API driver used by the tests."""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.boot = client.post("/api/studio/v1/bootstrap", json={"workspace_name": "Acme", "slug": "acme", "email": "owner@acme.test", "display_name": "Owner"}).json()
        self.ws = self.boot["workspace_id"]
        self.tokens = {"OWNER": self.boot["token"]}

    def add(self, role: str, email: str | None = None, kind: str = "HUMAN") -> str:
        res = self.client.post("/api/studio/v1/members", headers=self.h("OWNER"),
                               json={"email": email or f"{role.lower()}@acme.test", "display_name": role, "role": role, "kind": kind})
        assert res.status_code == 201, res.text
        key = role if email is None else email
        self.tokens[key] = res.json()["token"]
        self.tokens[f"{key}:id"] = res.json()["user_id"]
        return key

    def h(self, who: str = "OWNER", ws: str | None = None, **extra: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens[who]}", "X-Workspace-Id": ws or self.ws, **extra}

    def call(self, method: str, path: str, who: str = "OWNER", expect: int | None = None, **kw):
        headers = self.h(who, kw.pop("ws", None), **kw.pop("extra", {}))
        res = self.client.request(method, "/api/studio/v1" + path, headers=headers, **kw)
        if expect is not None:
            assert res.status_code == expect, f"{method} {path} -> {res.status_code} {res.text}"
        return res

    def campaign(self, name: str = "Spring", who: str = "OWNER") -> str:
        return self.call("POST", "/campaigns", who, 201, json={"name": name, "brief": {"product": "Cream", "objective": "launch"}}).json()["id"]

    def upload(self, data: bytes, purpose: dict, who: str = "EDITOR", campaign_id: str | None = None, mime: str = "image/png", filename: str = "a.png") -> dict:
        init = self.call("POST", "/uploads/init", who, 201, json={"filename": filename, "mime": mime, "size": len(data), "purpose": purpose, "campaign_id": campaign_id}).json()
        put = self.client.put(init["upload_url"], content=data)
        assert put.status_code == 200, put.text
        return self.call("POST", f"/uploads/{init['upload_id']}/complete", who, 200).json()

    def asset_version(self, asset_type: str, panel: str, seed: int, who: str = "EDITOR", campaign_id: str | None = None, **purpose) -> tuple[str, str]:
        done = self.upload(make_png(seed=seed), {"asset_type": asset_type, "name": f"{asset_type}-{seed}", "panel_code": panel, **purpose}, who, campaign_id)
        assert done["status"] == "INGESTED", done
        return done["detail"]["asset_id"], done["detail"]["asset_version_id"]


@pytest.fixture
def studio(tmp_path) -> Studio:
    settings = replace(Settings(), media_data_dir=tmp_path)
    app = create_app(settings=settings)
    app.state.v2_persistence_state = PersistenceBootstrapService(settings).bootstrap()
    api = Studio(TestClient(app))
    api.settings = settings
    api.add("EDITOR")
    api.add("REVIEWER")
    return api
