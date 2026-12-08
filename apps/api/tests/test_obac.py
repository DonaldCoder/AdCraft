"""End-to-end tests for Object-Based Access Control (OBAC) and ACL endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.auth.clerk import AuthenticatedUser
from app.auth.obac import resolve_optional_user
from app.core.config import Settings
from app.main import create_app


ALICE = AuthenticatedUser(
    user_id="user_alice",
    email="alice@example.com",
    display_name="Alice Chen",
)
BOB = AuthenticatedUser(
    user_id="user_bob",
    email="bob@example.com",
    display_name="Bob Lin",
)


@pytest.fixture()
def obac_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ADCRAFT_OBAC_ENFORCE", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)

    current_user_holder: dict[str, AuthenticatedUser | None] = {"user": None}

    settings = Settings(
        media_data_dir=tmp_path / "runtime",
    )
    app = create_app(settings)

    def _override_user() -> AuthenticatedUser | None:
        user = current_user_holder["user"]
        if user is not None:
            from app.persistence.database import create_v2_database
            from app.auth.obac import ObacService

            service = getattr(app.state, "obac_service", None)
            if not isinstance(service, ObacService):
                service = ObacService(create_v2_database(settings.media_data_dir).session_factory)
                app.state.obac_service = service
            service.sync_user(user)
        return user

    app.dependency_overrides[resolve_optional_user] = _override_user

    with TestClient(app) as client:
        yield client, current_user_holder


def _create_project(client: TestClient, name: str, key: str) -> dict[str, Any]:
    res = client.post(
        "/api/v2/projects",
        json={"name": name, "mode": "creation"},
        headers={"Idempotency-Key": key},
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_obac_project_lifecycle_and_acl_enforcement(obac_client) -> None:
    client, holder = obac_client

    # 1. Unauthenticated requests: /auth/me reports unauthenticated, /projects returns 401.
    holder["user"] = None
    me = client.get("/api/v2/auth/me")
    assert me.status_code == 200
    assert me.json() == {"authenticated": False, "auth_enforced": True, "user": None}

    unauth_projects = client.get("/api/v2/projects")
    assert unauth_projects.status_code == 401

    rec = client.get("/api/v2/assets/recommended")
    assert rec.status_code == 200

    # 2. Alice signs in and creates a project -> automatically becomes owner.
    holder["user"] = ALICE
    me_alice = client.get("/api/v2/auth/me")
    assert me_alice.status_code == 200
    assert me_alice.json()["authenticated"] is True
    assert me_alice.json()["user"]["user_id"] == ALICE.user_id

    created = _create_project(client, "Alice Campaign", "idem-obac-1")
    project_id = created["project_id"]
    workflow_id = created["workflow_id"]

    alice_list = client.get("/api/v2/projects")
    assert alice_list.status_code == 200
    items = alice_list.json()["items"]
    assert len(items) == 1
    assert items[0]["project_id"] == project_id
    assert items[0]["my_role"] == "owner"

    # 3. Bob signs in: cannot see or access Alice's project or workflow.
    holder["user"] = BOB
    bob_list = client.get("/api/v2/projects")
    assert bob_list.status_code == 200
    assert bob_list.json()["items"] == []

    assert client.get(f"/api/v2/projects/{project_id}").status_code == 403
    assert client.get(f"/api/v2/workflows/{workflow_id}").status_code == 403
    assert client.get(f"/api/v2/obac/project/{project_id}/permissions").status_code == 403

    # 4. Alice invites Bob by email as viewer.
    holder["user"] = ALICE
    grant_res = client.put(
        f"/api/v2/obac/project/{project_id}/permissions",
        json={"email": "bob@example.com", "role": "viewer"},
    )
    assert grant_res.status_code == 200, grant_res.text
    entries = grant_res.json()["entries"]
    assert len(entries) == 2
    bob_entry = next(e for e in entries if e["subject_email"] == "bob@example.com")
    assert bob_entry["role"] == "viewer"
    bob_entry_id = bob_entry["entry_id"]

    # 5. Bob as viewer can read project & workflow, but cannot edit, delete, or manage ACL.
    holder["user"] = BOB
    bob_list = client.get("/api/v2/projects")
    assert bob_list.status_code == 200
    assert len(bob_list.json()["items"]) == 1
    assert bob_list.json()["items"][0]["my_role"] == "viewer"

    proj_res = client.get(f"/api/v2/projects/{project_id}")
    assert proj_res.status_code == 200
    assert proj_res.json()["my_role"] == "viewer"
    etag = proj_res.headers["ETag"]

    assert client.get(f"/api/v2/workflows/{workflow_id}").status_code == 200
    assert (
        client.patch(
            f"/api/v2/projects/{project_id}",
            json={"name": "Bob Rename Attempt"},
            headers={"If-Match": etag},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/v2/projects/{project_id}",
            headers={"If-Match": etag},
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"/api/v2/obac/project/{project_id}/permissions",
            json={"email": "charlie@example.com", "role": "viewer"},
        ).status_code
        == 403
    )

    # 6. Alice upgrades Bob to editor -> Bob can PATCH project, still cannot DELETE or manage ACL.
    holder["user"] = ALICE
    upgrade_res = client.put(
        f"/api/v2/obac/project/{project_id}/permissions",
        json={"email": "bob@example.com", "role": "editor"},
    )
    assert upgrade_res.status_code == 200

    holder["user"] = BOB
    patch_res = client.patch(
        f"/api/v2/projects/{project_id}",
        json={"name": "Bob Edited Campaign"},
        headers={"If-Match": etag},
    )
    assert patch_res.status_code == 200, patch_res.text
    assert patch_res.json()["name"] == "Bob Edited Campaign"
    new_etag = patch_res.headers["ETag"]

    assert (
        client.delete(
            f"/api/v2/projects/{project_id}",
            headers={"If-Match": new_etag},
        ).status_code
        == 403
    )

    # 7. Last owner protection: Alice cannot demote or remove herself while she is the sole owner.
    holder["user"] = ALICE
    perms = client.get(f"/api/v2/obac/project/{project_id}/permissions").json()
    alice_entry_id = next(e["entry_id"] for e in perms["entries"] if e["subject_user_id"] == ALICE.user_id)

    demote_self = client.put(
        f"/api/v2/obac/project/{project_id}/permissions",
        json={"user_id": ALICE.user_id, "role": "editor"},
    )
    assert demote_self.status_code == 409

    delete_self = client.delete(
        f"/api/v2/obac/project/{project_id}/permissions/{alice_entry_id}"
    )
    assert delete_self.status_code == 409

    # 8. Alice revokes Bob's access -> Bob gets 403 again.
    revoke_res = client.delete(
        f"/api/v2/obac/project/{project_id}/permissions/{bob_entry_id}"
    )
    assert revoke_res.status_code == 200
    assert len(revoke_res.json()["entries"]) == 1

    holder["user"] = BOB
    assert client.get(f"/api/v2/projects/{project_id}").status_code == 403
    assert client.get("/api/v2/projects").json()["items"] == []
