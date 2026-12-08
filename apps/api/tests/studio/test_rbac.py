"""Workspace-level RBAC tests: roles, member role/status changes, last-owner protection, token rotation & revocation."""

from __future__ import annotations

from typing import Any


def _headers(token: str, ws: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Workspace-Id": ws}


def test_me_roles_and_viewer_read_only_enforcement(studio: Any):
    me = studio.call("GET", "/me", "OWNER", 200).json()
    assert me["role"] == "OWNER"
    assert "admin" in me["capabilities"]
    assert any(w["workspace_id"] == studio.ws for w in me["workspaces"])

    roles = studio.call("GET", "/roles", "OWNER", 200).json()
    assert [r["role"] for r in roles] == ["OWNER", "EDITOR", "REVIEWER", "VIEWER"]

    viewer = studio.call("POST", "/members", "OWNER", 201, json={
        "email": "viewer@example.com", "display_name": "Viewer", "role": "VIEWER",
    }).json()
    vh = _headers(viewer["token"], studio.ws)
    assert studio.client.get("/api/studio/v1/me", headers=vh).json()["capabilities"] == ["read"]
    assert studio.client.get("/api/studio/v1/dashboard", headers=vh).status_code == 200
    assert studio.client.get("/api/studio/v1/members", headers=vh).status_code == 200
    # VIEWER cannot write, approve, or admin
    assert studio.client.post("/api/studio/v1/campaigns", headers=vh, json={"name": "nope", "brief": {"goal": "test"}}).status_code == 403
    assert studio.client.post("/api/studio/v1/members", headers=vh, json={"email": "x@x.com", "display_name": "X", "role": "VIEWER"}).status_code == 403


def test_promote_to_owner_disable_remove_and_last_owner_guard(studio: Any):
    members = studio.call("GET", "/members", "OWNER", 200).json()
    owner_id = next(m["user_id"] for m in members if m["role"] == "OWNER")
    editor_id = next(m["user_id"] for m in members if m["role"] == "EDITOR")

    # Last active OWNER cannot be demoted, disabled, or removed
    assert studio.call("PATCH", f"/members/{owner_id}", "OWNER", 409, json={"role": "EDITOR"}).json()["error"]["code"] == "LAST_OWNER"
    assert studio.call("PATCH", f"/members/{owner_id}", "OWNER", 409, json={"status": "DISABLED"}).json()["error"]["code"] == "LAST_OWNER"
    assert studio.call("DELETE", f"/members/{owner_id}", "OWNER", 409).json()["error"]["code"] == "LAST_OWNER"

    # Non-OWNER cannot update or remove members
    assert studio.call("PATCH", f"/members/{editor_id}", "EDITOR", 403, json={"role": "OWNER"}).status_code == 403
    assert studio.call("DELETE", f"/members/{editor_id}", "REVIEWER", 403).status_code == 403

    # OWNER promotes EDITOR -> OWNER; now the original OWNER can be demoted safely
    promoted = studio.call("PATCH", f"/members/{editor_id}", "OWNER", 200, json={"role": "OWNER"}).json()
    assert promoted["role"] == "OWNER"
    # Promoted user now has admin capability and can demote the first owner
    demoted = studio.call("PATCH", f"/members/{owner_id}", "EDITOR", 200, json={"role": "REVIEWER"}).json()
    assert demoted["role"] == "REVIEWER"
    assert studio.call("PATCH", f"/members/{editor_id}", "OWNER", 403, json={"role": "VIEWER"}).status_code == 403

    # Restore first owner, then disable and remove a third member
    studio.call("PATCH", f"/members/{owner_id}", "EDITOR", 200, json={"role": "OWNER"})
    temp = studio.call("POST", "/members", "OWNER", 201, json={"email": "temp@example.com", "display_name": "Temp", "role": "EDITOR"}).json()
    th = _headers(temp["token"], studio.ws)
    assert studio.client.get("/api/studio/v1/me", headers=th).status_code == 200

    studio.call("PATCH", f"/members/{temp['user_id']}", "OWNER", 200, json={"status": "DISABLED"})
    assert studio.client.get("/api/studio/v1/me", headers=th).status_code == 403

    studio.call("PATCH", f"/members/{temp['user_id']}", "OWNER", 200, json={"status": "ACTIVE"})
    assert studio.client.get("/api/studio/v1/me", headers=th).status_code == 200

    assert studio.call("DELETE", f"/members/{temp['user_id']}", "OWNER", 200).json()["removed"] is True
    assert studio.client.get("/api/studio/v1/me", headers=th).status_code == 403


def test_token_rotation_revocation_and_cross_workspace_isolation(studio: Any):
    added = studio.call("POST", "/members", "OWNER", 201, json={"email": "rot@example.com", "display_name": "Rot", "role": "EDITOR"}).json()
    old_h = _headers(added["token"], studio.ws)
    assert studio.client.get("/api/studio/v1/me", headers=old_h).status_code == 200

    # User rotates own token: old token stops working, new token works
    rotated = studio.client.post(f"/api/studio/v1/members/{added['user_id']}/rotate-token", headers=old_h)
    assert rotated.status_code == 200
    new_h = _headers(rotated.json()["token"], studio.ws)
    assert studio.client.get("/api/studio/v1/me", headers=old_h).status_code == 401
    assert studio.client.get("/api/studio/v1/me", headers=new_h).status_code == 200

    # Logout / revoke current token
    assert studio.client.delete("/api/studio/v1/tokens/current", headers=new_h).status_code == 200
    assert studio.client.get("/api/studio/v1/me", headers=new_h).status_code == 401

    # Cross-workspace isolation: OWNER of ws2 cannot touch ws1 member
    ws2 = studio.client.post(
        "/api/studio/v1/workspaces",
        headers={"Authorization": f"Bearer {studio.tokens['OWNER']}"},
        json={"workspace_name": "Isolated", "slug": "isolated-rbac"},
    ).json()["workspace_id"]
    assert studio.call("PATCH", f"/members/{added['user_id']}", "OWNER", 404, ws=ws2, json={"role": "VIEWER"}).status_code == 404
    assert studio.call("DELETE", f"/members/{added['user_id']}", "OWNER", 404, ws=ws2).status_code == 404
    assert studio.call("POST", f"/members/{added['user_id']}/rotate-token", "OWNER", 404, ws=ws2).status_code == 404
