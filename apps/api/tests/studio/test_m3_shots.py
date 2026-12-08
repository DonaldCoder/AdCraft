"""m3: scenes, shots, exact-version references, Reference Resolver, Prompt Compiler. LLM traffic is the fakellm contract double."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.studio.identity import service_principal
from app.studio.models import StudioCampaign, StudioReferenceBundle, StudioShot, StudioShotPackage
from app.studio.shots import profile as prof
from app.studio.shots import service as shots
from tests.studio.fakellm import FakeLlm
from tests.studio.test_m2_agents import Env, approve_gate


@pytest.fixture
def env(studio):
    return Env(studio, FakeLlm())


def lock_asset(studio, version_id):
    if "r2@acme.test" not in studio.tokens:
        studio.add("REVIEWER", email="r2@acme.test")
    req = studio.call("POST", "/approvals", "EDITOR", 201, json={"gate_code": "ASSET_LOCK", "artifact_type": "ASSET_VERSION", "artifact_version_id": version_id, "lock_on_approval": True}).json()
    studio.call("PUT", f"/assets/versions/{version_id}/rights", "REVIEWER", 200, json={
        "status": "CLEARED", "allowed_use": ["PAID_SOCIAL"], "territory": ["CN"], "evidence_uri": "s3://evidence/1.pdf", "owner": "Acme"})
    studio.call("POST", f"/approvals/{req['id']}/decisions", "r2@acme.test", 201, json={"decision": "APPROVED", "artifact_version_id": version_id, "content_hash": req["content_hash"]})


def locked_assets(studio, cid):
    out = {}
    for key, kind, panel, seed in (("persona", "PERSONA_MASTER", "FRONT", 31), ("background", "BACKGROUND", "WIDE", 32), ("label", "PRODUCT_VISUAL", "LABEL-L0", 33)):
        _, ver = studio.asset_version(kind, panel, seed, campaign_id=cid)
        lock_asset(studio, ver)
        out[key] = ver
    return out


def to_assets_done(env):
    studio = env.studio
    env.drain()
    approve_gate(studio, "PRODUCT_FACT")
    approve_gate(studio, "CLAIM")
    env.advance()
    studio.call("POST", f"/campaigns/{env.campaign}/treatment-selection", "EDITOR", 201, json={"treatment_id": "t2"})
    env.advance()
    approve_gate(studio, "G1")
    view = env.drain()
    assert view["stage"] == "ASSET_PRODUCTION_DONE"


@pytest.fixture(name="shots_ready")
def shots_ready(env):
    to_assets_done(env)
    ids = locked_assets(env.studio, env.campaign)
    env.studio.call("POST", f"/campaigns/{env.campaign}/shots/start", "EDITOR", 202)
    view = env.drain()
    assert view["stage"] == "SHOTS_READY" and view["status"] == "COMPLETED", view
    return env, ids


def test_shots_require_locked_cleared_assets(env):
    to_assets_done(env)
    blocked = env.studio.call("POST", f"/campaigns/{env.campaign}/shots/start", "EDITOR", 409).json()["error"]
    assert blocked["code"] == "ASSETS_NOT_LOCKED"
    assert env.advance()["stage"] == "ASSET_PRODUCTION_DONE"
    assert not [t for t in env.tasks() if t in ("ACTION", "STORYBOARD")]


def test_shot_plan_profile_scenes_and_exact_refs(shots_ready):
    env, ids = shots_ready
    studio, cid = env.studio, env.campaign
    rows = studio.call("GET", f"/campaigns/{cid}/shots", "EDITOR", 200).json()
    assert [r["shot_code"] for r in rows] == sorted(prof.SHOT_PROFILE)
    assert [r["duration_ms"] for r in rows] == [2500, 2000, 3500, 2500, 2500, 2000]
    assert sum(r["duration_ms"] for r in rows) == 15000 and {r["aspect"] for r in rows} == {"9:16"}
    scenes = studio.call("GET", f"/campaigns/{cid}/scenes", "EDITOR", 200).json()
    assert [s["scene_code"] for s in scenes] == ["S1", "S2", "S3"] and all(s["conflict"] and s["stakes"] and s["turn"] for s in scenes)
    content = rows[0]["package"]["content"]
    assert {r["asset_version_id"] for r in content["references"]} == set(ids.values())
    assert content["subtitle"]["lang"] == "en-US" and content["ui_text"]["lang"] == "zh-CN"
    assert content["audio"] == {"dialogue": False, "voice_over": False}
    assert [t for t in env.tasks() if t in ("ACTION", "STORYBOARD")] and all(v[1] == "SUCCEEDED" for k, v in env.tasks().items() if k in ("ACTION", "STORYBOARD"))
    # A8 never saw anything but the pinned versions
    sent = [json.loads(r["body"]["messages"][1]["content"]) for r in env.fake.requests]
    a8 = next(c for c in sent if c["task_type"] == "STORYBOARD")
    assert {a["asset_version_id"] for a in a8["params"]["available_assets"]} == set(ids.values())
    # advancing again is idempotent
    assert env.advance()["stage"] == "SHOTS_READY"
    assert len(studio.call("GET", f"/campaigns/{cid}/shots", "EDITOR", 200).json()) == 6


def test_resolve_g2_compile_g3_and_immutability(shots_ready):
    env, ids = shots_ready
    studio, cid = env.studio, env.campaign
    pkg = studio.call("GET", f"/campaigns/{cid}/shots", "EDITOR", 200).json()[0]["package"]
    studio.call("POST", f"/shot-packages/{pkg['id']}/g2", "EDITOR", 409)
    assert studio.call("POST", f"/shot-packages/{pkg['id']}/compile", "EDITOR", 409).json()["error"]["code"] == "G2_NOT_APPROVED"
    res = studio.call("POST", f"/shot-packages/{pkg['id']}/resolve", "EDITOR", 200).json()
    assert res["status"] == "RESOLVED" and {r["asset_version_id"] for r in res["refs"]} == set(ids.values())
    assert all(r["version_hash"].startswith("sha256:") and r["panel_hash"].startswith("sha256:") for r in res["refs"])
    assert studio.call("POST", f"/shot-packages/{pkg['id']}/resolve", "EDITOR", 200).json()["bundle_hash"] == res["bundle_hash"]
    g2 = studio.call("POST", f"/shot-packages/{pkg['id']}/g2", "EDITOR", 201).json()
    assert g2["gate_code"] == "G2" and g2["content_hash"] == pkg["content_hash"]
    assert studio.call("POST", f"/shot-packages/{pkg['id']}/compile", "EDITOR", 409).json()["error"]["code"] == "G2_NOT_APPROVED"
    studio.call("POST", f"/approvals/{g2['id']}/decisions", "REVIEWER", 201, json={"decision": "APPROVED", "artifact_version_id": pkg["id"], "content_hash": pkg["content_hash"]})
    out = studio.call("POST", f"/shot-packages/{pkg['id']}/compile", "EDITOR", 201).json()
    assert out["status"] == "COMPILED" and out["blocking_checks"] == []
    body = out["prompt"]["body"]
    assert "[9:16]" in body and "No dialogue. No voice-over." in body and "LABEL-L0" in body and res["refs"][0]["panel_hash"][:19] in body
    assert {r["asset_version_id"] for r in out["prompt"]["references"]} == set(ids.values())
    # deterministic: compiling again yields the same prompt artifact
    again = studio.call("POST", f"/shot-packages/{pkg['id']}/compile", "EDITOR", 201).json()
    assert again["prompt"]["prompt_hash"] == out["prompt"]["prompt_hash"]
    # G3: the compiler's caller cannot approve their own prompt; another reviewer can
    g3 = studio.call("POST", f"/compiled-prompts/{out['id']}/g3", "EDITOR", 201).json()
    assert g3["gate_code"] == "G3" and g3["artifact_version_id"] == out["prompt_artifact_id"]
    assert studio.call("POST", f"/approvals/{g3['id']}/decisions", "EDITOR", 403, json={"decision": "APPROVED", "artifact_version_id": g3["artifact_version_id"], "content_hash": g3["content_hash"]}).status_code == 403
    studio.call("POST", f"/approvals/{g3['id']}/decisions", "REVIEWER", 201, json={"decision": "APPROVED", "artifact_version_id": g3["artifact_version_id"], "content_hash": g3["content_hash"]})
    # immutable rows
    for stmt in ("UPDATE studio_reference_bundles SET bundle_hash='x'", "UPDATE studio_shot_packages SET content_json='{}'", "DELETE FROM studio_compiled_prompts",
                 "UPDATE studio_compiled_prompts SET status='BLOCKED'"):
        with pytest.raises(DBAPIError), env.sessions() as s:
            s.execute(text(stmt))


def checks_for(env, mutate=None, bundle_mutate=None):
    """Run the twelve checks against an in-memory variant of shot package 1 (stored rows are immutable)."""

    with env.sessions() as s:
        ws = s.get(StudioCampaign, env.campaign).workspace_id
        p = service_principal(s, ws)
        shot = s.scalars(select(StudioShot).where(StudioShot.campaign_id == env.campaign).order_by(StudioShot.sequence)).first()
        pkg = s.scalars(select(StudioShotPackage).where(StudioShotPackage.shot_id == shot.id)).first()
        shots.resolve_references(s, p, pkg.id)
        s.flush()
        bundle = s.scalar(select(StudioReferenceBundle).where(StudioReferenceBundle.shot_package_id == pkg.id))
        content = json.loads(pkg.content_json)
        if mutate:
            mutate(content)
        variant = StudioShotPackage(id=pkg.id, workspace_id=pkg.workspace_id, shot_id=pkg.shot_id, version_no=pkg.version_no, content_json=json.dumps(content),
                                    content_hash=pkg.content_hash, source_artifact_ids_json="[]", created_by=pkg.created_by)
        if bundle_mutate:
            refs = bundle_mutate(json.loads(bundle.refs_json))
            bundle = StudioReferenceBundle(id=bundle.id, workspace_id=bundle.workspace_id, shot_package_id=bundle.shot_package_id, refs_json=json.dumps(refs),
                                           bundle_hash=bundle.bundle_hash, created_by=bundle.created_by)
        failed = shots.run_checks(s, p, variant, shot, bundle)
        s.rollback()
        return [f["check"] for f in failed]


def test_clean_package_passes_all_twelve_checks(shots_ready):
    assert checks_for(shots_ready[0]) == []


def set_(path, value):
    def apply(content):
        node = content
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value
    return apply


@pytest.mark.parametrize("name,mutate,expected", [
    ("claim", set_(["claims"], ["c-unapproved"]), "CLAIM_NOT_APPROVED"),
    ("label_source", set_(["label"], {"visible": True, "source": "GENERATED"}), "LABEL_NOT_L0"),
    ("state", set_(["action", "product_state_to"], "melted"), "PRODUCT_STATE_UNKNOWN"),
    ("action", set_(["action", "action_id"], "teleport"), "ACTION_NOT_ALLOWED"),
    ("duration", set_(["duration_s"], 4.0), "DURATION_INVALID"),
    ("aspect", set_(["aspect"], "16:9"), "ASPECT_INVALID"),
    ("subtitle", set_(["subtitle", "lang"], "zh-CN"), "TEXT_AUDIO_POLICY"),
    ("ui", set_(["ui_text", "lang"], "en-US"), "TEXT_AUDIO_POLICY"),
    ("voice", set_(["audio", "voice_over"], True), "TEXT_AUDIO_POLICY"),
    ("missing_ref", lambda c: c["references"].append({"role": "extra", "asset_version_id": "nope", "panel_code": "FRONT"}), "REFERENCE_MISSING"),
])
def test_content_checks_block(shots_ready, name, mutate, expected):
    assert expected in checks_for(shots_ready[0], mutate)


def test_label_without_l0_reference_blocks(shots_ready):
    failed = checks_for(shots_ready[0], bundle_mutate=lambda refs: [r for r in refs if r["panel_code"] != "LABEL-L0"])
    assert "LABEL_NOT_L0" in failed and "REFERENCE_MISSING" in failed


def test_hash_drift_blocks(shots_ready):
    def drift(refs):
        refs[0]["panel_hash"] = "sha256:" + "0" * 64
        return refs
    assert "REFERENCE_HASH_MISMATCH" in checks_for(shots_ready[0], bundle_mutate=drift)


def test_unknown_fact_behind_claim_blocks(shots_ready):
    env, _ = shots_ready
    # claim c1 rests on f1; make the register point at the UNKNOWN fact f2 via a variant ledger is impossible (immutable),
    # so assert the check on the approved-claims helper directly.
    with env.sessions() as s:
        claims, bad = shots._approved_claims(s, env.campaign)
        assert "c1" in claims and "f2" in bad and "f1" not in bad


def test_rights_revoked_and_unlocked_versions_block_compile(shots_ready):
    env, ids = shots_ready
    studio = env.studio
    pkg = studio.call("GET", f"/campaigns/{env.campaign}/shots", "EDITOR", 200).json()[1]["package"]
    studio.call("POST", f"/shot-packages/{pkg['id']}/resolve", "EDITOR", 200)
    g2 = studio.call("POST", f"/shot-packages/{pkg['id']}/g2", "EDITOR", 201).json()
    studio.call("POST", f"/approvals/{g2['id']}/decisions", "REVIEWER", 201, json={"decision": "APPROVED", "artifact_version_id": pkg["id"], "content_hash": pkg["content_hash"]})
    studio.call("PUT", f"/assets/versions/{ids['persona']}/rights", "REVIEWER", 200, json={"status": "EXPIRED", "allowed_use": [], "evidence_uri": "s3://e/2"})
    out = studio.call("POST", f"/shot-packages/{pkg['id']}/compile", "EDITOR", 201).json()
    assert out["status"] == "BLOCKED" and out["prompt_artifact_id"] is None
    assert "RIGHTS_NOT_CLEARED" in {c["check"] for c in out["blocking_checks"]}
    studio.call("POST", f"/compiled-prompts/{out['id']}/g3", "EDITOR", 409)


def test_unresolved_when_reference_is_not_locked(env):
    to_assets_done(env)
    _, ver = env.studio.asset_version("PERSONA_MASTER", "FRONT", 77, campaign_id=env.campaign)
    with env.sessions() as s:
        p = service_principal(s, s.get(StudioCampaign, env.campaign).workspace_id)
        out, err = shots._resolve_one(s, p, {"role": "persona", "asset_version_id": ver, "panel_code": "FRONT"})
    assert out is None and err == "REFERENCE_NOT_LOCKED"


def test_workspace_isolation_for_shots(shots_ready):
    env, _ = shots_ready
    studio = env.studio
    pkg = studio.call("GET", f"/campaigns/{env.campaign}/shots", "EDITOR", 200).json()[0]["package"]
    assert studio.call("GET", f"/shot-packages/{pkg['id']}", "REVIEWER", 200).json()["content_hash"] == pkg["content_hash"]
    studio.call("GET", f"/shot-packages/{pkg['id']}", "OWNER", 200)
    bad = {**studio.h("OWNER"), "X-Workspace-Id": "ws-other"}
    assert studio.client.get(f"/api/studio/v1/shot-packages/{pkg['id']}", headers=bad).status_code in (403, 404)
