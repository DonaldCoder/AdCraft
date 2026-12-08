"""Scenes, shot packages, Reference Resolver and the deterministic Prompt Compiler."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.studio import approvals, assets, pipelines
from app.studio import domain as d
from app.studio.core import Principal, audit, get_scoped, outbox
from app.studio.errors import StudioError
from app.studio.models import (
    StudioApprovalRequest,
    StudioArtifact,
    StudioAsset,
    StudioAssetVersion,
    StudioCampaign,
    StudioCompiledPrompt,
    StudioPanel,
    StudioReferenceBundle,
    StudioRights,
    StudioScene,
    StudioShot,
    StudioShotPackage,
)
from app.studio.shots import profile as prof

TEMPLATE_ID = "shot-video-prompt"
TEMPLATE = (
    "[{aspect}] [{duration_s}s] Shot {shot_code}. Scene: {scene}. Framing: {framing}.\n"
    "Action: {action} (product state {state_from} -> {state_to}).\n"
    "References: {references}.\n"
    "Label rule: {label_rule}\n"
    "Subtitle ({subtitle_lang}): \"{subtitle}\". UI text ({ui_lang}): \"{ui_text}\".\n"
    "No dialogue. No voice-over."
)


def _j(text: str | None) -> Any:
    return json.loads(text) if text else None


# ------------------------------------------------------------------ materialisation (called by the orchestrator)
REQUIRED_PANELS = {"PERSONA_MASTER": "FRONT", "BACKGROUND": "WIDE", "PRODUCT_VISUAL": "LABEL-L0"}


def collect_locked_assets(s: Session, workspace_id: str) -> list[dict[str, Any]]:
    """Exact LOCKED + CLEARED versions (highest version per asset). Pinned into the A7/A8 task params, never re-read as 'latest'."""

    out = []
    for asset in s.scalars(select(StudioAsset).where(StudioAsset.workspace_id == workspace_id).order_by(StudioAsset.asset_code)):
        version = s.scalars(select(StudioAssetVersion).where(StudioAssetVersion.asset_id == asset.id, StudioAssetVersion.status.in_(("LOCKED", "REFERENCED_BY_SHOT")),
                                                             StudioAssetVersion.rights_status == "CLEARED")
                            .order_by(StudioAssetVersion.version_no.desc())).first()
        if version is None:
            continue
        panels = [x.panel_code for x in s.scalars(select(StudioPanel).where(StudioPanel.asset_version_id == version.id).order_by(StudioPanel.panel_code))]
        out.append({"asset_code": asset.asset_code, "asset_type": asset.asset_type, "asset_version_id": version.id, "version_no": version.version_no,
                    "content_hash": version.content_hash, "panels": panels})
    return out


def missing_asset_types(assets: list[dict[str, Any]]) -> list[str]:
    return [f"{t}:{panel}" for t, panel in REQUIRED_PANELS.items() if not any(a["asset_type"] == t and panel in a["panels"] for a in assets)]


def validate_profile(storyboard: dict[str, Any], package_set: dict[str, Any], scenes: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    codes = [x["shot_code"] for x in storyboard["shots"]]
    if sorted(codes) != sorted(prof.SHOT_PROFILE):
        errors.append(f"SHOT_SET_MISMATCH:{sorted(codes)}")
    for shot in storyboard["shots"]:
        want = prof.SHOT_PROFILE.get(shot["shot_code"])
        if want is not None and abs(shot["duration_s"] - want) > 1e-9:
            errors.append(f"STORYBOARD_DURATION:{shot['shot_code']}")
    if abs(sum(x["duration_s"] for x in storyboard["shots"]) - prof.TOTAL_SECONDS) > 1e-9:
        errors.append("TOTAL_DURATION_NOT_15S")
    if sorted(x["shot_code"] for x in package_set["packages"]) != sorted(prof.SHOT_PROFILE):
        errors.append("PACKAGE_SET_MISMATCH")
    scene_codes = {x["scene_code"] for x in scenes}
    errors += [f"UNKNOWN_SCENE:{x['shot_code']}" for x in storyboard["shots"] if x["scene_code"] not in scene_codes]
    return errors


def materialize(s: Session, p: Principal, campaign_id: str, *, script_artifact: StudioArtifact, selected_treatment_id: str,
                storyboard: StudioArtifact, package_set: StudioArtifact, blueprint: StudioArtifact) -> list[str]:
    """Idempotently create scenes, shots and shot package v1. Returns validation errors (nothing is written when any)."""

    scripts = json.loads(script_artifact.content_json)["scripts"]
    script = next((x for x in scripts if x["treatment_id"] == selected_treatment_id), None)
    if script is None:
        return [f"NO_SCRIPT_FOR_TREATMENT:{selected_treatment_id}"]
    board, pset = json.loads(storyboard.content_json), json.loads(package_set.content_json)
    errors = validate_profile(board, pset, script["scenes"])
    actions = {x["shot_code"]: x for x in json.loads(blueprint.content_json)["shots"]}
    for pkg in pset["packages"]:
        act = actions.get(pkg["shot_code"])
        if act is None or (act["action_id"], act["product_state_from"], act["product_state_to"]) != (
                pkg["action"]["action_id"], pkg["action"]["product_state_from"], pkg["action"]["product_state_to"]):
            errors.append(f"ACTION_BLUEPRINT_MISMATCH:{pkg['shot_code']}")
    if errors:
        return errors
    now = d.now_iso()
    scene_rows: dict[str, StudioScene] = {}
    for i, sc in enumerate(script["scenes"], 1):
        row = s.scalar(select(StudioScene).where(StudioScene.campaign_id == campaign_id, StudioScene.scene_code == sc["scene_code"]))
        if row is None:
            row = StudioScene(id=d.new_id(), workspace_id=p.workspace_id, campaign_id=campaign_id, scene_code=sc["scene_code"], sequence=i,
                              beat=sc["beat"], conflict=sc["conflict"], stakes=sc["stakes"], turn=sc["turn"],
                              source_artifact_id=script_artifact.id, created_at=now, updated_at=now)
            s.add(row)
            s.flush()
        scene_rows[sc["scene_code"]] = row
    by_code = {x["shot_code"]: x for x in pset["packages"]}
    for seq, shot in enumerate(sorted(board["shots"], key=lambda x: x["shot_code"]), 1):
        code = shot["shot_code"]
        existing = s.scalar(select(StudioShot).where(StudioShot.campaign_id == campaign_id, StudioShot.shot_code == code))
        if existing is not None:
            continue
        row = StudioShot(id=d.new_id(), workspace_id=p.workspace_id, campaign_id=campaign_id, scene_id=scene_rows[shot["scene_code"]].id,
                         shot_code=code, sequence=seq, duration_ms=round(shot["duration_s"] * 1000), aspect=prof.ASPECT, created_at=now, updated_at=now)
        s.add(row)
        s.flush()
        content = {**by_code[code], "scene_code": shot["scene_code"], "framing": shot["framing"], "storyboard_description": shot["description"]}
        sources = [storyboard.id, package_set.id, blueprint.id]
        s.add(StudioShotPackage(id=d.new_id(), workspace_id=p.workspace_id, shot_id=row.id, version_no=1, content_json=d.canonical_json(content),
                                content_hash=d.hash_json({"shot": code, "version": 1, "content": content, "sources": sources}),
                                source_artifact_ids_json=d.canonical_json(sources), created_by=p.user_id, created_at=now, updated_at=now))
    audit(s, p, "shots.materialize", "campaign", campaign_id, {"shots": len(board["shots"])})
    s.flush()
    return []


# ------------------------------------------------------------------ views
def package_dict(s: Session, pkg: StudioShotPackage) -> dict[str, Any]:
    bundle = s.scalar(select(StudioReferenceBundle).where(StudioReferenceBundle.shot_package_id == pkg.id))
    g2 = s.scalars(select(StudioApprovalRequest).where(StudioApprovalRequest.workspace_id == pkg.workspace_id, StudioApprovalRequest.gate_code == "G2",
                                                       StudioApprovalRequest.artifact_version_id == pkg.id).order_by(StudioApprovalRequest.created_at.desc())).first()
    return {"id": pkg.id, "shot_id": pkg.shot_id, "version_no": pkg.version_no, "content": json.loads(pkg.content_json), "content_hash": pkg.content_hash,
            "bundle": None if bundle is None else {"id": bundle.id, "bundle_hash": bundle.bundle_hash, "refs": json.loads(bundle.refs_json)},
            "g2": None if g2 is None else {"approval_request_id": g2.id, "status": g2.status}}


def list_shots(s: Session, p: Principal, campaign_id: str) -> list[dict[str, Any]]:
    p.require("read")
    get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    out = []
    for shot in s.scalars(select(StudioShot).where(StudioShot.campaign_id == campaign_id).order_by(StudioShot.sequence)):
        pkg = s.scalars(select(StudioShotPackage).where(StudioShotPackage.shot_id == shot.id).order_by(StudioShotPackage.version_no.desc())).first()
        comp = None if pkg is None else s.scalars(select(StudioCompiledPrompt).where(StudioCompiledPrompt.shot_package_id == pkg.id)
                                                  .order_by(StudioCompiledPrompt.created_at.desc(), StudioCompiledPrompt.id.desc())).first()
        out.append({"id": shot.id, "shot_code": shot.shot_code, "sequence": shot.sequence, "duration_ms": shot.duration_ms, "aspect": shot.aspect,
                    "scene_id": shot.scene_id, "package": None if pkg is None else package_dict(s, pkg),
                    "compile": None if comp is None else compiled_dict(comp)})
    return out


def list_scenes(s: Session, p: Principal, campaign_id: str) -> list[dict[str, Any]]:
    p.require("read")
    get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    return [{"id": x.id, "scene_code": x.scene_code, "sequence": x.sequence, "beat": x.beat, "conflict": x.conflict, "stakes": x.stakes, "turn": x.turn}
            for x in s.scalars(select(StudioScene).where(StudioScene.campaign_id == campaign_id).order_by(StudioScene.sequence))]


def get_package(s: Session, p: Principal, package_id: str) -> dict[str, Any]:
    p.require("read")
    return package_dict(s, get_scoped(s, StudioShotPackage, p, package_id, "SHOT_PACKAGE_NOT_FOUND"))


# ------------------------------------------------------------------ Reference Resolver
def _resolve_one(s: Session, p: Principal, ref: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    version = s.get(StudioAssetVersion, ref["asset_version_id"])
    if version is None or version.workspace_id != p.workspace_id:
        return None, "ASSET_VERSION_NOT_FOUND"
    if version.status not in ("LOCKED", "REFERENCED_BY_SHOT"):
        return None, "REFERENCE_NOT_LOCKED"
    if version.rights_status != "CLEARED":
        return None, "RIGHTS_NOT_CLEARED"
    panel = s.scalar(select(StudioPanel).where(StudioPanel.asset_version_id == version.id, StudioPanel.panel_code == ref["panel_code"]))
    if panel is None:
        return None, "PANEL_NOT_IN_VERSION"
    asset = s.get(StudioAsset, version.asset_id)
    if asset is not None and asset.asset_type == "BACKGROUND":
        pipelines.validate_shot_spatial_inheritance(ref, version)
    newest = s.scalar(select(func.max(StudioAssetVersion.version_no)).where(StudioAssetVersion.asset_id == version.asset_id))
    return {"role": ref["role"], "asset_id": asset.id, "asset_code": asset.asset_code, "asset_type": asset.asset_type, "asset_version_id": version.id,
            "version_no": version.version_no, "version_hash": version.content_hash, "panel_id": panel.id, "panel_code": panel.panel_code,
            "panel_hash": panel.content_hash, "newer_version_exists": bool(newest and newest > version.version_no)}, None


def resolve_references(s: Session, p: Principal, package_id: str) -> dict[str, Any]:
    """Pin exactly the versions the package names. Fails closed; never substitutes 'latest' or a newer version."""

    p.require("write")
    pkg = get_scoped(s, StudioShotPackage, p, package_id, "SHOT_PACKAGE_NOT_FOUND")
    existing = s.scalar(select(StudioReferenceBundle).where(StudioReferenceBundle.shot_package_id == pkg.id))
    if existing is not None:
        return {"status": "RESOLVED", "bundle_id": existing.id, "bundle_hash": existing.bundle_hash, "refs": json.loads(existing.refs_json), "errors": []}
    resolved, errors = [], []
    for ref in json.loads(pkg.content_json)["references"]:
        out, err = _resolve_one(s, p, ref)
        if err:
            errors.append({"role": ref["role"], "asset_version_id": ref["asset_version_id"], "code": err})
        else:
            resolved.append(out)
    if errors or not resolved:
        return {"status": "UNRESOLVED", "bundle_id": None, "bundle_hash": None, "refs": resolved,
                "errors": errors or [{"code": "REFERENCE_MISSING", "role": None, "asset_version_id": None}]}
    resolved.sort(key=lambda x: (x["role"], x["asset_version_id"], x["panel_code"]))
    now = d.now_iso()
    row = StudioReferenceBundle(id=d.new_id(), workspace_id=p.workspace_id, shot_package_id=pkg.id, refs_json=d.canonical_json(resolved),
                                bundle_hash=d.hash_json({"package": pkg.content_hash, "refs": resolved}), created_by=p.user_id, created_at=now, updated_at=now)
    s.add(row)
    for item in resolved:
        assets.record_usage(s, p, item["asset_version_id"], "SHOT_PACKAGE", pkg.id, item["role"], item["panel_id"])
    s.flush()
    audit(s, p, "shots.resolve", "shot_package", pkg.id, {"bundle": row.bundle_hash})
    return {"status": "RESOLVED", "bundle_id": row.id, "bundle_hash": row.bundle_hash, "refs": resolved, "errors": []}


# ------------------------------------------------------------------ G2
def request_g2(s: Session, p: Principal, package_id: str) -> dict[str, Any]:
    p.require("write")
    pkg = get_scoped(s, StudioShotPackage, p, package_id, "SHOT_PACKAGE_NOT_FOUND")
    if s.scalar(select(StudioReferenceBundle).where(StudioReferenceBundle.shot_package_id == pkg.id)) is None:
        raise StudioError("BUNDLE_NOT_RESOLVED", "Resolve all references before requesting G2.", 409)
    shot = s.get(StudioShot, pkg.shot_id)
    return approvals.request_approval(s, p, gate_code="G2", artifact_type="SHOT_PACKAGE", artifact_version_id=pkg.id, campaign_id=shot.campaign_id)


# ------------------------------------------------------------------ Prompt Compiler
def _approved_claims(s: Session, campaign_id: str) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """Claims from a ClaimRegister whose CLAIM gate is APPROVED, plus fact ids that are not CONFIRMED_BY_SOURCE."""

    claims: dict[str, dict[str, Any]] = {}
    bad_facts: set[str] = set()
    for reg in s.scalars(select(StudioArtifact).where(StudioArtifact.campaign_id == campaign_id, StudioArtifact.artifact_type == "ClaimRegister")):
        ok = s.scalar(select(StudioApprovalRequest.id).where(StudioApprovalRequest.gate_code == "CLAIM", StudioApprovalRequest.artifact_version_id == reg.id,
                                                             StudioApprovalRequest.status == "APPROVED", StudioApprovalRequest.content_hash == reg.content_hash))
        if ok:
            claims.update({c["claim_id"]: c for c in json.loads(reg.content_json)["claims"]})
    for led in s.scalars(select(StudioArtifact).where(StudioArtifact.campaign_id == campaign_id, StudioArtifact.artifact_type == "FactLedger")):
        bad_facts |= {f["fact_id"] for f in json.loads(led.content_json)["facts"] if f["status"] != "CONFIRMED_BY_SOURCE"}
    return claims, bad_facts


def run_checks(s: Session, p: Principal, pkg: StudioShotPackage, shot: StudioShot, bundle: StudioReferenceBundle | None) -> list[dict[str, Any]]:
    """Return one entry per failed blocking check (empty list == compilable). Pure function of stored state."""

    content = json.loads(pkg.content_json)
    failed: list[dict[str, Any]] = []

    def fail(code: str, detail: Any) -> None:
        failed.append({"check": code, "index": prof.CHECKS.index(code) + 1, "detail": detail})

    declared = {(r["role"], r["asset_version_id"], r["panel_code"]) for r in content["references"]}
    pinned = json.loads(bundle.refs_json) if bundle is not None else []
    have = {(r["role"], r["asset_version_id"], r["panel_code"]) for r in pinned}
    if bundle is None or not declared or declared != have:
        fail("REFERENCE_MISSING", sorted(declared - have) if bundle is not None else "no resolved bundle")
    not_locked, no_rights, mismatch = [], [], []
    for r in pinned:
        version = s.get(StudioAssetVersion, r["asset_version_id"])
        panel = s.get(StudioPanel, r["panel_id"])
        if version is None or panel is None or version.content_hash != r["version_hash"] or panel.content_hash != r["panel_hash"]:
            mismatch.append(r["asset_version_id"])
            continue
        if version.status not in ("LOCKED", "REFERENCED_BY_SHOT"):
            not_locked.append(version.id)
        rights = s.scalar(select(StudioRights).where(StudioRights.asset_version_id == version.id))
        if version.rights_status != "CLEARED" or rights is None or rights.status != "CLEARED":
            no_rights.append(version.id)
    if not_locked:
        fail("REFERENCE_NOT_LOCKED", not_locked)
    if no_rights:
        fail("RIGHTS_NOT_CLEARED", no_rights)
    if mismatch:
        fail("REFERENCE_HASH_MISMATCH", mismatch)
    claims, bad_facts = _approved_claims(s, shot.campaign_id)
    unapproved = [c for c in content["claims"] if c not in claims]
    if unapproved:
        fail("CLAIM_NOT_APPROVED", unapproved)
    unknown = sorted({f for c in content["claims"] if c in claims for f in claims[c]["fact_ids"] if f in bad_facts})
    if unknown:
        fail("FACT_UNKNOWN", unknown)
    label = content["label"]
    has_l0 = any(r["panel_code"] == "LABEL-L0" and r["asset_type"] == "PRODUCT_VISUAL" for r in pinned)
    if label["visible"] and (label["source"] != "L0" or not has_l0):
        fail("LABEL_NOT_L0", {"source": label["source"], "l0_reference_present": has_l0})
    states = {}
    for art in s.scalars(select(StudioArtifact).where(StudioArtifact.campaign_id == shot.campaign_id, StudioArtifact.artifact_type == "ProductStateDictionary")
                         .order_by(StudioArtifact.created_at)):
        states = {x["state_id"]: x for x in json.loads(art.content_json)["states"]}
    act = content["action"]
    missing_states = [x for x in (act["product_state_from"], act["product_state_to"]) if x not in states]
    if missing_states:
        fail("PRODUCT_STATE_UNKNOWN", missing_states)
    elif not any(t["action_id"] == act["action_id"] and t["to"] == act["product_state_to"] for t in states[act["product_state_from"]].get("transitions", [])):
        fail("ACTION_NOT_ALLOWED", act)
    if abs(content["duration_s"] - prof.SHOT_PROFILE.get(shot.shot_code, -1)) > 1e-9 or shot.duration_ms != round(content["duration_s"] * 1000):
        fail("DURATION_INVALID", {"duration_s": content["duration_s"], "expected": prof.SHOT_PROFILE.get(shot.shot_code)})
    if content["aspect"] != prof.ASPECT or shot.aspect != prof.ASPECT:
        fail("ASPECT_INVALID", content["aspect"])
    policy = []
    if content["subtitle"]["lang"] != prof.SUBTITLE_LANG:
        policy.append("subtitle must be en-US")
    if content["ui_text"]["lang"] != prof.UI_LANG:
        policy.append("UI text must be zh-CN")
    if content["audio"]["dialogue"] or content["audio"]["voice_over"]:
        policy.append("dialogue/voice-over forbidden")
    if policy:
        fail("TEXT_AUDIO_POLICY", policy)
    return failed


def compiled_dict(row: StudioCompiledPrompt) -> dict[str, Any]:
    return {"id": row.id, "shot_package_id": row.shot_package_id, "status": row.status, "bundle_hash": row.bundle_hash,
            "prompt_artifact_id": row.prompt_artifact_id, "blocking_checks": json.loads(row.checks_json), "compiler_version": row.compiler_version}


def compile_prompt(s: Session, p: Principal, package_id: str) -> dict[str, Any]:
    """G2 must be approved for this exact package hash. Any failed check yields a BLOCKED record and no prompt."""

    p.require("write")
    pkg = get_scoped(s, StudioShotPackage, p, package_id, "SHOT_PACKAGE_NOT_FOUND")
    g2 = s.scalar(select(StudioApprovalRequest).where(StudioApprovalRequest.workspace_id == p.workspace_id, StudioApprovalRequest.gate_code == "G2",
                                                      StudioApprovalRequest.artifact_version_id == pkg.id, StudioApprovalRequest.content_hash == pkg.content_hash,
                                                      StudioApprovalRequest.status == "APPROVED"))
    if g2 is None:
        raise StudioError("G2_NOT_APPROVED", "The exact shot package version must be approved at G2 before compiling.", 409)
    shot = s.get(StudioShot, pkg.shot_id)
    bundle = s.scalar(select(StudioReferenceBundle).where(StudioReferenceBundle.shot_package_id == pkg.id))
    failed = run_checks(s, p, pkg, shot, bundle)
    now = d.now_iso()
    if failed:
        row = StudioCompiledPrompt(id=d.new_id(), workspace_id=p.workspace_id, shot_package_id=pkg.id, bundle_hash=bundle.bundle_hash if bundle else None, status="BLOCKED",
                                   checks_json=d.canonical_json(failed), compiler_version=prof.COMPILER_VERSION, created_by=p.user_id, created_at=now, updated_at=now)
        s.add(row)
        s.flush()
        audit(s, p, "shots.compile_blocked", "shot_package", pkg.id, {"checks": [f["check"] for f in failed]})
        return compiled_dict(row)
    content = json.loads(pkg.content_json)
    scene = s.scalar(select(StudioScene).where(StudioScene.id == shot.scene_id))
    pinned = json.loads(bundle.refs_json)
    refs_text = "; ".join(f"{r['role']}={r['asset_code']} v{r['version_no']} panel {r['panel_code']} ({r['panel_hash'][:19]})" for r in pinned)
    label = content["label"]
    variables = {
        "aspect": prof.ASPECT, "duration_s": content["duration_s"], "shot_code": shot.shot_code,
        "scene": f"{scene.beat} / conflict: {scene.conflict} / stakes: {scene.stakes} / turn: {scene.turn}" if scene else "",
        "framing": content["framing"], "action": content["storyboard_description"], "state_from": content["action"]["product_state_from"],
        "state_to": content["action"]["product_state_to"], "references": refs_text,
        "label_rule": "copy the LABEL-L0 reference panel pixel-exact; never generate or redraw label text." if label["visible"] else "label not visible in this shot.",
        "subtitle_lang": prof.SUBTITLE_LANG, "subtitle": content["subtitle"]["text"], "ui_lang": prof.UI_LANG, "ui_text": content["ui_text"]["text"],
    }
    prompt = approvals.build_prompt(s, p, template_id=TEMPLATE_ID, template_version=1, template=TEMPLATE, variables=variables,
                                    references=[{"asset_version_id": r["asset_version_id"], "panel_code": r["panel_code"]} for r in pinned])
    row = StudioCompiledPrompt(id=d.new_id(), workspace_id=p.workspace_id, shot_package_id=pkg.id, bundle_hash=bundle.bundle_hash, status="COMPILED",
                               prompt_artifact_id=prompt["id"], checks_json="[]", compiler_version=prof.COMPILER_VERSION, created_by=p.user_id, created_at=now, updated_at=now)
    s.add(row)
    s.flush()
    audit(s, p, "shots.compile", "shot_package", pkg.id, {"prompt_hash": prompt["prompt_hash"]})
    outbox(s, p, "shot_package", pkg.id, "shot.prompt_compiled", {"prompt_id": prompt["id"]})
    return {**compiled_dict(row), "prompt": prompt}


def request_g3(s: Session, p: Principal, compiled_id: str) -> dict[str, Any]:
    p.require("write")
    row = get_scoped(s, StudioCompiledPrompt, p, compiled_id, "COMPILED_PROMPT_NOT_FOUND")
    if row.status != "COMPILED" or not row.prompt_artifact_id:
        raise StudioError("COMPILE_BLOCKED", "Blocked compilations cannot go to G3.", 409)
    shot = s.get(StudioShot, s.get(StudioShotPackage, row.shot_package_id).shot_id)
    return approvals.request_approval(s, p, gate_code="G3", artifact_type="PROMPT_ARTIFACT", artifact_version_id=row.prompt_artifact_id, campaign_id=shot.campaign_id)
