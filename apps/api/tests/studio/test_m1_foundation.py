"""m1: workspace isolation, uploads/ingestion, immutable versions, reuse, approvals/locks, prompts, bibles."""

from __future__ import annotations

import sqlite3

import pytest

from .conftest import make_png

pytestmark = pytest.mark.integration


def test_unauthenticated_and_cross_workspace_isolation(studio):
    assert studio.client.get("/api/studio/v1/assets").status_code == 401
    cid = studio.campaign()
    studio.call("GET", f"/campaigns/{cid}", expect=200)
    # second workspace is impossible via bootstrap; a stranger token has no membership
    other = studio.call("GET", f"/campaigns/{cid}", "EDITOR", ws="not-a-workspace")
    assert other.status_code == 403
    ws2 = studio.call("POST", "/workspaces", "OWNER", 201, json={"workspace_name": "Rival", "slug": "rival"}).json()["workspace_id"]
    # same owner, other workspace: nothing from the first one is visible or addressable
    assert studio.call("GET", f"/campaigns/{cid}", ws=ws2).status_code == 404
    assert studio.call("GET", "/campaigns", ws=ws2, expect=200).json() == []
    asset_id, ver = studio.asset_version("PERSONA_MASTER", "FRONT", 5)
    assert studio.call("GET", f"/assets/{asset_id}", ws=ws2).status_code == 404
    assert studio.call("GET", "/assets", ws=ws2, expect=200).json()["items"] == []
    assert studio.call("POST", "/prompts/build", ws=ws2, json={"template_id": "t", "template": "x", "references": [{"asset_version_id": ver}]}).status_code == 404
    assert studio.call("GET", f"/assets/{asset_id}", "EDITOR", ws=ws2).status_code == 403
    assert studio.client.post("/api/studio/v1/bootstrap", json={"workspace_name": "x", "slug": "xx", "email": "e@e", "display_name": "e"}).status_code == 409


def test_roles_limit_writes(studio):
    cid = studio.campaign()
    assert studio.call("POST", "/campaigns", "REVIEWER", json={"name": "n", "brief": {"product": "p", "objective": "o"}}).status_code == 403
    assert studio.call("POST", "/members", "EDITOR", json={"email": "z@z", "display_name": "z", "role": "EDITOR"}).status_code == 403
    assert studio.call("POST", "/campaigns", "EDITOR", json={"name": "n", "brief": {"product": "p", "objective": "o"}, "budget_limit_fen": 99999}).status_code == 403
    camp = studio.call("GET", f"/campaigns/{cid}", expect=200).json()
    assert camp["budget_limit_fen"] == 16000 and camp["currency"] == "CNY"


def test_idempotent_campaign_create(studio):
    body = {"name": "Idem", "brief": {"product": "p", "objective": "o"}}
    a = studio.call("POST", "/campaigns", expect=201, json=body, extra={"Idempotency-Key": "k1"}).json()
    b = studio.call("POST", "/campaigns", expect=201, json=body, extra={"Idempotency-Key": "k1"}).json()
    assert a["id"] == b["id"] and len(studio.call("GET", "/campaigns").json()) == 1
    clash = studio.call("POST", "/campaigns", json={**body, "name": "Other"}, extra={"Idempotency-Key": "k1"})
    assert clash.status_code == 409 and clash.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_two_phase_upload_validates_real_content(studio):
    purpose = {"asset_type": "PERSONA_MASTER", "name": "Mia", "panel_code": "FRONT"}
    done = studio.upload(make_png(16, 12, seed=1), purpose)
    assert done["status"] == "INGESTED" and done["detail"]["width"] == 16
    asset = studio.call("GET", f"/assets/{done['detail']['asset_id']}", expect=200).json()
    assert asset["asset_code"] == "PM-001" and asset["versions"][0]["version_no"] == 1
    ver = studio.call("GET", f"/assets/{asset['id']}/versions/{asset['versions'][0]['id']}", expect=200).json()
    assert ver["panels"][0]["content_hash"].startswith("sha256:") and ver["provenance"]["source_type"] == "UPLOAD"
    img = studio.call("GET", f"/panels/{ver['panels'][0]['id']}/content", expect=200)
    assert img.content == make_png(16, 12, seed=1)
    # not an image although declared PNG -> quarantined, never becomes an asset
    bad = studio.upload(b"<html>not an image</html>", purpose)
    assert bad["status"] == "QUARANTINED" and bad["error_code"] == "UNSUPPORTED_FILE_TYPE"
    assert len(studio.call("GET", "/assets", expect=200).json()["items"]) == 1
    # MIME lies
    lie = studio.upload(make_png(seed=2), purpose, mime="image/jpeg")
    assert lie["status"] == "QUARANTINED" and lie["error_code"] == "MIME_MISMATCH"
    # duplicate content is detected, no second asset
    dup = studio.upload(make_png(16, 12, seed=1), purpose)
    assert dup["detail"]["duplicate_of_version_id"] == ver["id"] and "asset_id" not in dup["detail"]


def test_upload_signature_and_workspace_checks(studio):
    init = studio.call("POST", "/uploads/init", "EDITOR", 201, json={"filename": "a.png", "mime": "image/png", "size": 10,
                       "purpose": {"asset_type": "BACKGROUND", "name": "b", "panel_code": "WIDE"}}).json()
    tampered = init["upload_url"].replace("sig=", "sig=00")
    assert studio.client.put(tampered, content=b"x").status_code == 403
    assert studio.call("POST", f"/uploads/{init['upload_id']}/complete", "EDITOR").status_code == 409
    assert studio.call("POST", "/uploads/init", "EDITOR", json={"filename": "a.exe", "mime": "application/x-msdownload", "size": 3, "purpose": {}}).status_code == 422


def test_versions_are_immutable_and_changes_create_new_versions(studio):
    asset_id, v1 = studio.asset_version("PERSONA_MASTER", "FRONT", 10)
    done = studio.upload(make_png(seed=11), {"asset_id": asset_id, "panel_code": "FRONT"})
    v2 = done["detail"]["asset_version_id"]
    assert v2 != v1
    asset = studio.call("GET", f"/assets/{asset_id}", expect=200).json()
    assert asset["current_version_id"] == v2 and [v["status"] for v in asset["versions"]] == ["SUPERSEDED", "READY_FOR_APPROVAL"]
    db = sqlite3.connect(_db_path(studio))
    with pytest.raises(sqlite3.DatabaseError, match="STUDIO_IMMUTABLE"):
        db.execute("UPDATE studio_asset_versions SET content_hash='x' WHERE id=?", (v1,))
    with pytest.raises(sqlite3.DatabaseError, match="STUDIO_IMMUTABLE"):
        db.execute("DELETE FROM studio_asset_panels")
    with pytest.raises(sqlite3.DatabaseError, match="STUDIO_APPEND_ONLY"):
        db.execute("UPDATE studio_audit_log SET action='x'")


def _db_path(studio):
    from app.core.config import get_settings
    from app.persistence.database import resolve_v2_database_path
    return resolve_v2_database_path(studio.client.app.dependency_overrides[get_settings]().media_data_dir)


def _approve_and_lock(studio, version_id, producer="EDITOR", gate="ASSET_LOCK"):
    studio.call("GET", "/assets", expect=200)  # smoke
    row = studio.call("POST", "/approvals", producer, 201, json={"gate_code": gate, "artifact_type": "ASSET_VERSION", "artifact_version_id": version_id, "lock_on_approval": True}).json()
    return row


def _clear_rights(studio, version_id):
    studio.call("PUT", f"/assets/versions/{version_id}/rights", "REVIEWER", 200, json={
        "status": "CLEARED", "allowed_use": ["PAID_SOCIAL"], "territory": ["CN"], "evidence_uri": "s3://evidence/1.pdf", "owner": "Acme"})


def test_approval_lock_flow_and_guards(studio):
    cid = studio.campaign()
    asset_id, ver = studio.asset_version("PERSONA_MASTER", "FRONT", 20, campaign_id=cid)
    req = _approve_and_lock(studio, ver)
    # producer cannot approve own; wrong hash is refused; rights must be cleared first
    version = studio.call("GET", f"/assets/{asset_id}/versions/{ver}", expect=200).json()
    body = {"decision": "APPROVED", "artifact_version_id": ver, "content_hash": version["content_hash"]}
    studio.add("REVIEWER", email="r2@acme.test")
    assert studio.call("POST", f"/approvals/{req['id']}/decisions", "EDITOR", json=body).status_code == 403
    assert studio.call("POST", f"/approvals/{req['id']}/decisions", "r2@acme.test", json={**body, "content_hash": "sha256:bad"}).json()["error"]["code"] == "APPROVAL_TARGET_MISMATCH"
    blocked = studio.call("POST", f"/approvals/{req['id']}/decisions", "r2@acme.test", json=body)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "RIGHTS_NOT_CLEARED"
    _clear_rights(studio, ver)
    # an editor (non-reviewer) cannot decide
    assert studio.call("POST", f"/approvals/{req['id']}/decisions", "EDITOR", json=body).status_code == 403
    ok = studio.call("POST", f"/approvals/{req['id']}/decisions", "r2@acme.test", 201, json=body).json()
    assert ok["locked"] is True and ok["status"] == "APPROVED"
    assert studio.call("GET", f"/assets/{asset_id}/versions/{ver}", expect=200).json()["status"] == "LOCKED"
    # exactly one decision per request
    again = studio.call("POST", f"/approvals/{req['id']}/decisions", "r2@acme.test", json=body)
    assert again.status_code == 409
    # owner who produced the asset also cannot approve it
    aid2, ver2 = studio.asset_version("PERSONA_MASTER", "FRONT", 21, who="OWNER")
    req2 = studio.call("POST", "/approvals", "OWNER", 201, json={"gate_code": "G2", "artifact_type": "ASSET_VERSION", "artifact_version_id": ver2}).json()
    v2 = studio.call("GET", f"/assets/{aid2}/versions/{ver2}", expect=200).json()
    own = studio.call("POST", f"/approvals/{req2['id']}/decisions", "OWNER", json={"decision": "APPROVED", "artifact_version_id": ver2, "content_hash": v2["content_hash"]})
    assert own.json()["error"]["code"] == "SELF_APPROVAL_FORBIDDEN"
    # producer cannot clear their own rights
    own_rights = studio.call("PUT", f"/assets/versions/{ver2}/rights", "OWNER", json={"status": "CLEARED", "allowed_use": ["X"], "evidence_uri": "u"})
    assert own_rights.status_code in (403,)


def test_concurrent_decisions_have_a_single_winner(studio):
    import concurrent.futures as cf
    asset_id, ver = studio.asset_version("BACKGROUND", "WIDE", 30)
    _clear_rights(studio, ver)
    req = studio.call("POST", "/approvals", "EDITOR", 201, json={"gate_code": "G2", "artifact_type": "ASSET_VERSION", "artifact_version_id": ver, "lock_on_approval": True}).json()
    chash = studio.call("GET", f"/assets/{asset_id}/versions/{ver}", expect=200).json()["content_hash"]
    studio.add("REVIEWER", email="ra@acme.test")
    studio.add("REVIEWER", email="rb@acme.test")
    body = {"decision": "APPROVED", "artifact_version_id": ver, "content_hash": chash}
    with cf.ThreadPoolExecutor(2) as pool:
        codes = sorted(f.result().status_code for f in [pool.submit(studio.call, "POST", f"/approvals/{req['id']}/decisions", who, json=body) for who in ("ra@acme.test", "rb@acme.test")])
    assert codes == [201, 409]
    db = sqlite3.connect(_db_path(studio))
    assert db.execute("SELECT count(*) FROM studio_asset_locks").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM studio_approval_decisions").fetchone()[0] == 1


def test_exact_version_references_and_downstream_impact(studio):
    cid = studio.campaign()
    pm_asset, pm_v1 = studio.asset_version("PERSONA_MASTER", "FRONT", 40, campaign_id=cid)
    _clear_rights(studio, pm_v1)
    req = studio.call("POST", "/approvals", "EDITOR", 201, json={"gate_code": "ASSET_LOCK", "artifact_type": "ASSET_VERSION", "artifact_version_id": pm_v1, "lock_on_approval": True}).json()
    h1 = studio.call("GET", f"/assets/{pm_asset}/versions/{pm_v1}", expect=200).json()["content_hash"]
    studio.call("POST", f"/approvals/{req['id']}/decisions", "REVIEWER", 201, json={"decision": "APPROVED", "artifact_version_id": pm_v1, "content_hash": h1})
    # prompt can pin only LOCKED exact versions
    unlocked_asset, unlocked_v = studio.asset_version("BACKGROUND", "WIDE", 41)
    refused = studio.call("POST", "/prompts/build", "EDITOR", json={"template_id": "t", "template": "A {who}", "variables": {"who": "Mia"}, "references": [{"asset_version_id": unlocked_v}]})
    assert refused.json()["error"]["code"] == "ASSET_VERSION_NOT_LOCKED"
    prompt = studio.call("POST", "/prompts/build", "EDITOR", 201, json={"template_id": "t", "template": "A {who}", "variables": {"who": "Mia"}, "references": [{"asset_version_id": pm_v1, "panel_code": "FRONT"}]}).json()
    assert prompt["references"][0]["content_hash"] == h1 and prompt["references"][0]["panel_hash"].startswith("sha256:")
    again = studio.call("POST", "/prompts/build", "EDITOR", 201, json={"template_id": "t", "template": "A {who}", "variables": {"who": "Mia"}, "references": [{"asset_version_id": pm_v1, "panel_code": "FRONT"}]}).json()
    assert again["id"] == prompt["id"]
    # consumer uses v1, then a new PM version arrives
    wo = studio.call("POST", "/assets/work-orders", "EDITOR", 201, json={"campaign_id": cid, "asset_type": "CHARACTER_SHEET", "requirements": {"parent_refs": [{"asset_id": pm_asset, "version_id": pm_v1}]}}).json()
    from app.studio.models import StudioAssetUsage  # noqa: F401
    db = sqlite3.connect(_db_path(studio))
    db.execute("INSERT INTO studio_asset_usages (id, workspace_id, asset_version_id, consumer_type, consumer_id, reference_role, status, created_at, updated_at) VALUES ('u1', ?, ?, 'SHOT_PACKAGE', 'SH-002', 'PERSONA', 'CURRENT', 'n', 'n')", (studio.ws, pm_v1))
    db.execute("INSERT INTO studio_asset_usages (id, workspace_id, asset_version_id, consumer_type, consumer_id, reference_role, status, created_at, updated_at) VALUES ('u2', ?, ?, 'GENERATION_RECORD', 'GR-1', 'PERSONA', 'CURRENT', 'n', 'n')", (studio.ws, pm_v1))
    db.commit()
    db.close()
    studio.upload(make_png(seed=42), {"asset_id": pm_asset, "panel_code": "FRONT"})
    impacts = studio.call("GET", f"/assets/{pm_asset}/impacts", expect=200).json()
    actions = {a["consumer_id"]: a["action"] for a in impacts[0]["affected"]}
    assert actions == {"SH-002": "STALE_REFERENCE", "GR-1": "PRESERVED"}
    # old locked version keeps its status and hash; prompt reference still points at v1 exactly
    old = studio.call("GET", f"/assets/{pm_asset}/versions/{pm_v1}", expect=200).json()
    assert old["status"] == "LOCKED" and old["content_hash"] == h1
    assert studio.call("GET", f"/prompts/{prompt['id']}", expect=200).json()["references"][0]["asset_version_id"] == pm_v1
    assert wo["status"] == "REQUESTED"


def test_prompt_review_and_revision_never_mutate(studio):
    prompt = studio.call("POST", "/prompts/build", "EDITOR", 201, json={"template_id": "t", "template": "Shot {n}", "variables": {"n": 1}}).json()
    assert studio.call("POST", f"/prompts/{prompt['id']}/reviews", "EDITOR", json={"prompt_hash": prompt["prompt_hash"], "decision": "APPROVED"}).status_code == 403
    assert studio.call("POST", f"/prompts/{prompt['id']}/reviews", "REVIEWER", json={"prompt_hash": "bad", "decision": "APPROVED"}).json()["error"]["code"] == "PROMPT_HASH_MISMATCH"
    studio.call("POST", f"/prompts/{prompt['id']}/reviews", "REVIEWER", 201, json={"prompt_hash": prompt["prompt_hash"], "decision": "APPROVED"})
    assert studio.call("GET", f"/prompts/{prompt['id']}", expect=200).json()["review_status"] == "APPROVED"
    rev = studio.call("POST", f"/prompts/{prompt['id']}/revisions", "EDITOR", 201, json={"body": "Shot 1, tighter"}).json()
    assert rev["id"] != prompt["id"] and rev["parent_prompt_id"] == prompt["id"]
    assert studio.call("GET", f"/prompts/{rev['id']}", expect=200).json()["review_status"] == "PENDING"
    assert studio.call("GET", f"/prompts/{prompt['id']}", expect=200).json()["body"] == "Shot 1"


def test_reuse_engine_rules_and_partial_patch(studio):
    cid = studio.campaign()
    # Character sheet with 3 of 6 panels, locked & cleared
    asset_id, v1 = studio.asset_version("CHARACTER_SHEET", "CLOSE-FRONT", 50, campaign_id=cid, compat={"persona_identity_version": "pm-v1"})
    for i, code in enumerate(("CLOSE-LEFT", "CLOSE-RIGHT")):
        studio.upload(make_png(seed=51 + i), {"asset_id": asset_id, "panel_code": code})
    cur = studio.call("GET", f"/assets/{asset_id}", expect=200).json()
    # each upload of a single panel to an asset creates a version holding only that panel; build the 3-panel version via work order instead
    wo0 = studio.call("POST", "/assets/work-orders", "EDITOR", 201, json={"campaign_id": cid, "asset_type": "CHARACTER_SHEET", "requirements": {"name": "Sheet A", "panels": ["CLOSE-FRONT", "CLOSE-LEFT", "CLOSE-RIGHT"], "compat": {"persona_identity_version": "pm-v1"}}}).json()
    studio.call("POST", f"/assets/work-orders/{wo0['id']}/reuse-check", "EDITOR", 200)
    ups = {code: studio.upload(make_png(seed=60 + i), {"attach_only": True, "panel_code": code})["id"] for i, code in enumerate(("CLOSE-FRONT", "CLOSE-LEFT", "CLOSE-RIGHT"))}
    done = studio.call("POST", f"/assets/work-orders/{wo0['id']}/fulfill", "EDITOR", 200, json={"upload_ids": ups, "compat": {"persona_identity_version": "pm-v1"}}).json()
    ver = done["output_version"]
    assert done["status"] in ("REUSE_CHECK", "READY_FOR_APPROVAL")
    sheet_id = ver["asset_id"]
    _clear_rights(studio, ver["id"])
    req = studio.call("POST", "/approvals", "EDITOR", 201, json={"gate_code": "ASSET_LOCK", "artifact_type": "ASSET_VERSION", "artifact_version_id": ver["id"], "lock_on_approval": True}).json()
    studio.call("POST", f"/approvals/{req['id']}/decisions", "REVIEWER", 201, json={"decision": "APPROVED", "artifact_version_id": ver["id"], "content_hash": ver["content_hash"]})
    # new work order for 6 panels, same identity -> REUSE_PARTIAL, only 3 to generate
    wo = studio.call("POST", "/assets/work-orders", "EDITOR", 201, json={"campaign_id": cid, "asset_type": "CHARACTER_SHEET", "asset_id": sheet_id, "required_panels": ["CLOSE-FRONT", "CLOSE-LEFT", "CLOSE-RIGHT", "FULL-FRONT", "FULL-SIDE", "FULL-BACK"], "requirements": {"intended_use": "PAID_SOCIAL", "territory": "CN", "compat": {"persona_identity_version": "pm-v1"}}}).json()
    chk = studio.call("POST", f"/assets/work-orders/{wo['id']}/reuse-check", "EDITOR", 200).json()
    assert chk["reuse_result"] == "REUSE_PARTIAL"
    assert sorted(p["panel_code"] for p in chk["panels"] if p["status"] == "REUSED") == ["CLOSE-FRONT", "CLOSE-LEFT", "CLOSE-RIGHT"]
    missing = [p["panel_code"] for p in chk["panels"] if p["status"] == "MISSING"]
    assert missing == ["FULL-BACK", "FULL-FRONT", "FULL-SIDE"]
    # fill only the missing panels -> new version carries over originals by hash
    ups2 = {code: studio.upload(make_png(seed=70 + i), {"attach_only": True, "panel_code": code})["id"] for i, code in enumerate(missing)}
    out = studio.call("POST", f"/assets/work-orders/{wo['id']}/fulfill", "EDITOR", 200, json={"upload_ids": ups2}).json()
    assert out["status"] == "READY_FOR_APPROVAL" and out["still_missing"] == []
    v2 = studio.call("GET", f"/assets/{sheet_id}/versions/{out['output_version']['id']}", expect=200).json()
    assert {x["panel_code"] for x in v2["panels"]} == {"CLOSE-FRONT", "CLOSE-LEFT", "CLOSE-RIGHT", "FULL-BACK", "FULL-FRONT", "FULL-SIDE"}
    old = {x["panel_code"]: x["content_hash"] for x in studio.call("GET", f"/assets/{sheet_id}/versions/{ver['id']}", expect=200).json()["panels"]}
    assert all(x["content_hash"] == old[x["panel_code"]] for x in v2["panels"] if x["panel_code"] in old)
    assert v2["view_sets"][0]["kind"] == "CHARACTER_SHEET"
    # incompatible identity -> REJECT_INCOMPATIBLE; the first locked version is untouched
    wo3 = studio.call("POST", "/assets/work-orders", "EDITOR", 201, json={"campaign_id": cid, "asset_type": "CHARACTER_SHEET", "asset_id": sheet_id, "requirements": {"compat": {"persona_identity_version": "pm-v2"}}}).json()
    assert studio.call("POST", f"/assets/work-orders/{wo3['id']}/reuse-check", "EDITOR", 200).json()["reuse_result"] == "REJECT_INCOMPATIBLE"
    # rights that do not cover the use block reuse
    wo4 = studio.call("POST", "/assets/work-orders", "EDITOR", 201, json={"campaign_id": cid, "asset_type": "CHARACTER_SHEET", "asset_id": sheet_id, "requirements": {"intended_use": "BROADCAST_TV"}}).json()
    detail = studio.call("POST", f"/assets/work-orders/{wo4['id']}/reuse-check", "EDITOR", 200).json()
    assert detail["reuse_result"] == "REJECT_INCOMPATIBLE" and "USE_NOT_COVERED" in detail["reuse_detail"]["candidates"][0]["reasons"]
    # no candidates at all
    wo5 = studio.call("POST", "/assets/work-orders", "EDITOR", 201, json={"campaign_id": cid, "asset_type": "ANCHOR_MAP"}).json()
    assert studio.call("POST", f"/assets/work-orders/{wo5['id']}/reuse-check", "EDITOR", 200).json()["reuse_result"] == "REJECT_INCOMPATIBLE"
    assert cur["id"]


def test_product_visual_material_states_must_be_independent(studio):
    cid = studio.campaign()
    wo = studio.call("POST", "/assets/work-orders", "EDITOR", 201, json={"campaign_id": cid, "asset_type": "PRODUCT_VISUAL", "requirements": {"name": "Cream", "panels": ["FRONT", "MAT-EXTRUDED", "MAT-SPREAD", "MAT-THIN"]}}).json()
    studio.call("POST", f"/assets/work-orders/{wo['id']}/reuse-check", "EDITOR", 200)
    same = make_png(seed=80)
    codes = ["FRONT", "MAT-EXTRUDED", "MAT-SPREAD", "MAT-THIN"]
    ups = {c: studio.upload(same if c.startswith("MAT-S") or c == "MAT-EXTRUDED" else make_png(seed=81), {"attach_only": True, "panel_code": c})["id"] for c in codes}
    states = {"EXTRUDED": "MAT-EXTRUDED", "SPREAD": "MAT-SPREAD", "THIN_LAYER": "MAT-THIN"}
    bad = studio.call("POST", f"/assets/work-orders/{wo['id']}/fulfill", "EDITOR", json={"upload_ids": ups, "material_states": states})
    assert bad.json()["error"]["code"] == "MATERIAL_STATES_NOT_INDEPENDENT"
    ups = {c: studio.upload(make_png(seed=90 + i), {"attach_only": True, "panel_code": c})["id"] for i, c in enumerate(codes)}
    good = studio.call("POST", f"/assets/work-orders/{wo['id']}/fulfill", "EDITOR", 200, json={"upload_ids": ups, "material_states": states}).json()
    full = studio.call("GET", f"/assets/{good['output_version']['asset_id']}/versions/{good['output_version']['id']}", expect=200).json()
    assert {m["state_kind"] for m in full["material_states"]} == {"EXTRUDED", "SPREAD", "THIN_LAYER"}
    assert len({m["panel_id"] for m in full["material_states"]}) == 3
    assert set(full["manifest"]["coverage"]["missing"]) == {"BACK", "BOTTOM", "CAP", "DISPENSER", "LABEL-L0", "LEFT", "RIGHT", "TOP"}


def test_extra_angle_work_order_is_parented_to_exact_version(studio):
    cid = studio.campaign()
    pm, v1 = studio.asset_version("PERSONA_MASTER", "FRONT", 100, campaign_id=cid)
    wo = studio.call("POST", f"/assets/{pm}/extra-angles", "EDITOR", 201, json={"campaign_id": cid, "angle_name": "three-quarter"}).json()
    assert wo["operation"] == "ADD_PANELS" and wo["requirements"]["parent_refs"][0]["version_id"] == v1
    up = studio.upload(make_png(seed=101), {"attach_only": True, "panel_code": "ANGLE"})
    studio.call("POST", f"/assets/work-orders/{wo['id']}/reuse-check", "EDITOR", 200)
    out = studio.call("POST", f"/assets/work-orders/{wo['id']}/fulfill", "EDITOR", 200, json={"upload_ids": {"ANGLE": up["id"]}}).json()
    assert out["output_version"]["parent_refs"][0]["version_id"] == v1
    assert out["output_version"]["manifest"]["asset_type"] == "EXTRA_ANGLE"


def test_bibles_brand_profile_dashboard_and_canvas_link(studio):
    for kind, content in {"CHARACTER": {"name": "Mia", "identity_traits": ["x"]}, "BACKGROUND": {"name": "Lab", "location": "l", "lighting": "soft"},
                          "PRODUCT_VISUAL": {"sku": "S1", "packaging_states": []}, "WARDROBE": {"name": "w", "items": []},
                          "AUDIENCE": {"segments": []}, "STYLE": {"palette": [], "tone": "warm"}}.items():
        res = studio.call("POST", "/bibles", "EDITOR", 201, json={"bible_type": kind, "key": "main", "content": content}).json()
        assert res["version_no"] == 1
        v2 = studio.call("POST", "/bibles", "EDITOR", 201, json={"bible_type": kind, "key": "main", "content": {**content, "note": "v2"}}).json()
        assert v2["version_no"] == 2 and v2["content_hash"] != res["content_hash"]
    assert studio.call("POST", "/bibles", "EDITOR", json={"bible_type": "STYLE", "key": "k", "content": {}}).json()["error"]["code"] == "BIBLE_INCOMPLETE"
    assert len(studio.call("GET", "/bibles?bible_type=STYLE", expect=200).json()) == 2
    brand = {"name": "Acme", "logo": "l", "palette": ["#fff"], "fonts": ["Inter"], "tone": "warm", "disclaimers": [], "default_style": "clean"}
    assert studio.call("PUT", "/brand-profile", "EDITOR").status_code in (403, 422)
    b1 = studio.call("PUT", "/brand-profile", "OWNER", 200, json=brand).json()
    cid = studio.campaign()
    assert studio.call("GET", f"/campaigns/{cid}", expect=200).json()["brand_profile_version_id"] == b1["id"]
    # canvas link requires a real AdCraft canvas workflow
    assert studio.call("PUT", f"/campaigns/{cid}/canvas/nope", "EDITOR").json()["error"]["code"] == "CANVAS_NOT_FOUND"
    dash = studio.call("GET", "/dashboard", expect=200).json()
    assert dash["campaigns"] == 1 and dash["unpublished_outbox"] > 0
    db = sqlite3.connect(_db_path(studio))
    assert db.execute("SELECT count(*) FROM studio_audit_log WHERE action='bible.version'").fetchone()[0] == 12
    assert db.execute("SELECT count(*) FROM studio_outbox_events WHERE event_type='campaign.created'").fetchone()[0] == 1
