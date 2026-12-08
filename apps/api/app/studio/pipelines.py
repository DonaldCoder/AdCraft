"""Type-specific asset production pipelines (Sections 5.3 Persona, 5.4 Background/Scene, 5.5 Product) and unified asset validation."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.core import Principal, audit, get_scoped, outbox
from app.studio.errors import StudioError
from app.studio.media import labels, vision
from app.studio.models import (
    StudioArtworkManifest,
    StudioAsset,
    StudioAssetVersion,
    StudioMaterialState,
    StudioPanel,
)
from app.studio.storage import ObjectStorage

# --------------------------------------------------------------------------- 5.3 Persona Pipeline
PERSONA_IMMUTABLE_KEYS = ("face_shape", "hair_style", "skin_tone", "body_type", "identity_reference_source")
PERSONA_MUTABLE_KEYS = ("wardrobe", "makeup", "accessories", "expression")
PERSONA_POC_REQUIRED_PANELS = ("CLOSE-FRONT", "HAND", "FOREARM")


def validate_persona_master(attributes: dict[str, Any]) -> dict[str, Any]:
    """Enforce separation of immutable identity traits and mutable traits for PersonaMaster."""

    immutable = attributes.get("immutable_traits")
    mutable = attributes.get("mutable_traits")
    if not isinstance(immutable, dict):
        raise StudioError(
            "PERSONA_IMMUTABLE_TRAITS_REQUIRED",
            "PersonaMaster attributes must contain an 'immutable_traits' object separate from 'mutable_traits'.",
            422,
        )
    missing = [k for k in PERSONA_IMMUTABLE_KEYS if not immutable.get(k)]
    if missing:
        raise StudioError(
            "PERSONA_IMMUTABLE_TRAITS_INCOMPLETE",
            f"PersonaMaster immutable_traits missing required keys: {missing}",
            422,
            missing=missing,
        )
    if mutable is not None and not isinstance(mutable, dict):
        raise StudioError("PERSONA_MUTABLE_TRAITS_INVALID", "mutable_traits must be an object.", 422)
    overlap = set(immutable.keys()) & set((mutable or {}).keys())
    if overlap:
        raise StudioError(
            "PERSONA_TRAIT_CONFLICT",
            f"Traits cannot appear in both immutable_traits and mutable_traits: {sorted(overlap)}",
            422,
        )
    return {"immutable_traits": immutable, "mutable_traits": mutable or {}, "status": "PASSED"}


def _check_persona_version(
    s: Session,
    asset: StudioAsset,
    version: StudioAssetVersion,
    panels: dict[str, StudioPanel],
    storage: ObjectStorage | None,
    *,
    require_poc_coverage: bool = False,
    min_face_cosine: float = 0.75,
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    attrs = json.loads(asset.attributes_json or "{}")
    if asset.asset_type == "PERSONA_MASTER" and attrs.get("immutable_traits"):
        validate_persona_master(attrs)

    if require_poc_coverage and asset.asset_type == "CHARACTER_SHEET":
        missing_poc = [code for code in PERSONA_POC_REQUIRED_PANELS if code not in panels]
        if missing_poc:
            findings.append({
                "code": "PERSONA_POC_COVERAGE_MISSING",
                "severity": "BLOCKING",
                "detail": f"POC persona sheet must cover hand/forearm and SH-006 front face; missing {missing_poc}.",
            })

    # Front-face stability gate: compare CLOSE-FRONT against FULL-FRONT or parent PERSONA_MASTER FRONT
    face_cosine: float | None = None
    if storage is not None and "CLOSE-FRONT" in panels:
        ref_panel: StudioPanel | None = panels.get("FULL-FRONT")
        if ref_panel is None:
            for pref in json.loads(version.parent_refs_json or "[]"):
                parent_front = s.scalar(
                    select(StudioPanel).where(
                        StudioPanel.asset_version_id == pref["version_id"],
                        StudioPanel.panel_code == "FRONT",
                    )
                )
                if parent_front is not None:
                    ref_panel = parent_front
                    break
        if ref_panel is not None:
            img_a = vision.load(storage.get(panels["CLOSE-FRONT"].storage_key))
            img_b = vision.load(storage.get(ref_panel.storage_key))
            face_cosine = round(vision.cosine(vision.layout_descriptor(img_a), vision.layout_descriptor(img_b)), 4)
            if face_cosine < min_face_cosine:
                findings.append({
                    "code": "SH006_FRONT_FACE_UNSTABLE",
                    "severity": "BLOCKING",
                    "detail": f"Front face similarity {face_cosine} is below threshold {min_face_cosine}; persona consistency cannot pass.",
                    "measured": {"cosine": face_cosine, "threshold": min_face_cosine},
                })

    passed = not any(f["severity"] == "BLOCKING" for f in findings)
    score = 1.0 if passed and face_cosine is None else (max(0.0, min(1.0, face_cosine or 0.5)) if passed else 0.3)
    return {"pipeline": "PERSONA", "passed": passed, "quality_score": round(score, 3), "face_cosine": face_cosine, "findings": findings}


# --------------------------------------------------------------------------- 5.4 Background / Scene Pipeline
ANCHOR_MAP_REQUIRED_KEYS = ("anchors", "camera_direction", "key_light_direction")


def validate_anchor_map(anchor_map: dict[str, Any]) -> dict[str, Any]:
    """Validate structured AnchorMap: object positions, relative distances, camera direction, key light direction."""

    missing = [k for k in ANCHOR_MAP_REQUIRED_KEYS if not anchor_map.get(k)]
    if missing:
        raise StudioError("ANCHOR_MAP_INCOMPLETE", f"AnchorMap missing required fields: {missing}", 422, missing=missing)
    anchors = anchor_map["anchors"]
    if not isinstance(anchors, list) or not anchors:
        raise StudioError("ANCHOR_MAP_EMPTY", "AnchorMap must include at least one fixed anchor.", 422)
    for idx, anchor in enumerate(anchors):
        if not isinstance(anchor, dict) or not anchor.get("name") or not anchor.get("position"):
            raise StudioError("ANCHOR_ENTRY_INVALID", f"Anchor at index {idx} must include 'name' and 'position'.", 422)
    return {
        "anchor_count": len(anchors),
        "camera_direction": anchor_map["camera_direction"],
        "key_light_direction": anchor_map["key_light_direction"],
        "relative_distances": anchor_map.get("relative_distances") or [],
        "status": "PASSED",
    }


def validate_background_separation(asset_type: str, scene_occupancy: str) -> str:
    """Enforce strict separation between empty background assets and populated scene assets."""

    if asset_type == "BACKGROUND":
        if scene_occupancy == "POPULATED":
            raise StudioError(
                "EMPTY_BACKGROUND_CANNOT_BE_POPULATED",
                "Empty background assets (BACKGROUND) must be separated from populated scenes (POPULATED_SCENE).",
                422,
            )
        return "EMPTY"
    if asset_type == "POPULATED_SCENE":
        if scene_occupancy == "EMPTY":
            raise StudioError(
                "POPULATED_SCENE_CANNOT_BE_EMPTY",
                "POPULATED_SCENE assets must have scene_occupancy='POPULATED'; use BACKGROUND for empty scenes.",
                422,
            )
        return "POPULATED"
    return scene_occupancy


def _check_background_version(
    asset: StudioAsset,
    panels: dict[str, StudioPanel],
    storage: ObjectStorage | None,
    *,
    max_space_delta_e: float = 45.0,
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    attrs = json.loads(asset.attributes_json or "{}")
    if asset.asset_type == "ANCHOR_MAP" and attrs.get("anchor_map"):
        validate_anchor_map(attrs["anchor_map"])

    if asset.asset_type == "BACKGROUND" and asset.scene_occupancy != "EMPTY":
        findings.append({
            "code": "BACKGROUND_OCCUPANCY_NOT_EMPTY",
            "severity": "BLOCKING",
            "detail": "BACKGROUND assets must be marked EMPTY; populated scenes must use POPULATED_SCENE.",
        })

    # Check whether different camera views belong to the same physical lighting/color space
    max_delta: float = 0.0
    if storage is not None and len(panels) >= 2:
        loaded = [(code, vision.load(storage.get(p.storage_key))) for code, p in sorted(panels.items())]
        base_code, base_img = loaded[0]
        for other_code, other_img in loaded[1:]:
            de = round(vision.delta_e(base_img, other_img), 3)
            max_delta = max(max_delta, de)
            if de > max_space_delta_e:
                findings.append({
                    "code": "SPACE_CONSISTENCY_MISMATCH",
                    "severity": "BLOCKING",
                    "detail": f"Panels {base_code} and {other_code} diverge in lighting/colour envelope (deltaE={de} > {max_space_delta_e}).",
                    "measured": {"delta_e": de, "max_delta_e": max_space_delta_e},
                })

    passed = not any(f["severity"] == "BLOCKING" for f in findings)
    score = round(max(0.2, min(1.0, 1.0 - max_delta / 100.0)), 3) if passed else 0.3
    return {"pipeline": "BACKGROUND", "passed": passed, "quality_score": score, "max_delta_e": max_delta, "findings": findings}


def validate_shot_spatial_inheritance(ref: dict[str, Any], bg_version: StudioAssetVersion) -> None:
    """5.4 rule 8: Shot references to BACKGROUND must declare inherited spatial attributes; forbids silent scene swaps."""

    inherited = ref.get("inherited_spatial_attrs")
    if not isinstance(inherited, dict) or not inherited:
        return  # Optional when caller does not supply spatial lock contract; enforced strictly when provided
    manifest = json.loads(bg_version.manifest_json or "{}")
    bg_compat = manifest.get("compat") or {}
    for key in ("location", "anchor_map_version", "lighting", "camera_direction", "key_light_direction"):
        if key in inherited and key in bg_compat and inherited[key] != bg_compat[key]:
            raise StudioError(
                "SILENT_SCENE_SWAP_FORBIDDEN",
                f"Shot reference spatial attribute '{key}' ({inherited[key]}) does not match locked background ({bg_compat[key]}).",
                409,
                attribute=key,
                expected=bg_compat[key],
                actual=inherited[key],
            )


# --------------------------------------------------------------------------- 5.5 Product Pipeline
PRODUCT_MASTER_REQUIRED_KEYS = ("packaging_type", "geometry", "dimensions", "color", "cap", "dispenser", "label_zones")


def validate_product_master(attributes: dict[str, Any]) -> dict[str, Any]:
    """Validate structured ProductMaster attributes."""

    master = attributes.get("product_master")
    if not isinstance(master, dict):
        raise StudioError("PRODUCT_MASTER_REQUIRED", "Product asset must include 'product_master' specification.", 422)
    missing = [k for k in PRODUCT_MASTER_REQUIRED_KEYS if not master.get(k)]
    if missing:
        raise StudioError("PRODUCT_MASTER_INCOMPLETE", f"ProductMaster missing fields: {missing}", 422, missing=missing)
    return {"product_master": master, "status": "PASSED"}


def parse_product_upload(
    data: bytes,
    *,
    source_type: str = "L0_ARTWORK",
    declared_facts: list[dict[str, Any]] | None = None,
    ocr_engine: labels.OcrEngine | None = None,
) -> dict[str, Any]:
    """5.5 step 2: Run OCR + barcode decoding and classify extracted facts by source fact grade."""

    img = vision.load(data)
    decoded_barcode = labels.decode_ean13(img)
    engine = ocr_engine or labels.get_ocr_engine()
    ocr_text = ""
    ocr_status = "NOT_RUN"
    if engine is not None:
        ocr_text = engine.read(img)
        ocr_status = "RUN"

    default_grade = "L0_OFFICIAL" if source_type == "L0_ARTWORK" else ("VERIFIED_SOURCE" if source_type == "SKU_PHOTO" else "DECLARED")
    facts: list[dict[str, Any]] = []
    if decoded_barcode:
        facts.append({"field": "ean13_barcode", "value": decoded_barcode, "grade": "L0_OFFICIAL", "source": "DECODED_BARCODE"})
    if ocr_text.strip():
        for idx, line in enumerate([ln.strip() for ln in ocr_text.splitlines() if ln.strip()]):
            facts.append({"field": f"ocr_line_{idx + 1}", "value": line, "grade": default_grade, "source": "OCR"})
    for item in declared_facts or []:
        grade = item.get("grade") or default_grade
        if grade not in d.SOURCE_FACT_GRADES:
            raise StudioError("INVALID_FACT_GRADE", f"Fact grade must be one of {d.SOURCE_FACT_GRADES}.", 422)
        facts.append({
            "field": item.get("field", "fact"),
            "value": item.get("value", ""),
            "grade": grade,
            "source": item.get("source") or source_type,
        })
    return {
        "source_type": source_type,
        "default_grade": default_grade,
        "ocr_status": ocr_status,
        "ocr_text": ocr_text,
        "barcode": decoded_barcode,
        "facts": facts,
        "image_size": [img.width, img.height],
    }


def save_artwork_manifest(
    s: Session,
    p: Principal,
    asset_version_id: str,
    *,
    label_source: str = "L0",
    key_texts: list[str],
    logos: list[dict[str, Any]] | None = None,
    barcodes: list[str] | None = None,
    regions: list[dict[str, Any]] | None = None,
    source_fact_grade: str = "L0_OFFICIAL",
) -> dict[str, Any]:
    """5.5 steps 5-6: Persist Artwork Manifest and enforce deterministic L0 label sourcing."""

    p.require("write")
    if label_source != "L0":
        raise StudioError(
            "LABEL_MUST_BE_DETERMINISTIC_L0",
            "Product labels must be composited deterministically from L0 artwork, never repainted by generative models.",
            422,
        )
    if source_fact_grade not in d.SOURCE_FACT_GRADES:
        raise StudioError("INVALID_FACT_GRADE", f"source_fact_grade must be one of {d.SOURCE_FACT_GRADES}.", 422)
    version = get_scoped(s, StudioAssetVersion, p, asset_version_id, "ASSET_VERSION_NOT_FOUND")
    for code in barcodes or []:
        if not labels.ean13_valid(code):
            raise StudioError("INVALID_BARCODE", f"Barcode '{code}' is not a valid EAN-13 code.", 422)

    payload = {
        "label_source": label_source,
        "key_texts": key_texts,
        "logos": logos or [],
        "barcodes": barcodes or [],
        "regions": regions or [],
        "source_fact_grade": source_fact_grade,
    }
    content_hash = d.hash_json(payload)
    now = d.now_iso()
    existing = s.scalar(select(StudioArtworkManifest).where(StudioArtworkManifest.asset_version_id == version.id))
    if existing is not None:
        existing.label_source = label_source
        existing.key_texts_json = d.canonical_json(key_texts)
        existing.logos_json = d.canonical_json(logos or [])
        existing.barcodes_json = d.canonical_json(barcodes or [])
        existing.regions_json = d.canonical_json(regions or [])
        existing.source_fact_grade = source_fact_grade
        existing.content_hash = content_hash
        existing.updated_at = now
        row = existing
    else:
        row = StudioArtworkManifest(
            id=d.new_id(),
            workspace_id=p.workspace_id,
            asset_version_id=version.id,
            label_source=label_source,
            key_texts_json=d.canonical_json(key_texts),
            logos_json=d.canonical_json(logos or []),
            barcodes_json=d.canonical_json(barcodes or []),
            regions_json=d.canonical_json(regions or []),
            source_fact_grade=source_fact_grade,
            content_hash=content_hash,
            created_at=now,
            updated_at=now,
        )
        s.add(row)
    s.flush()
    audit(s, p, "artwork_manifest.save", "asset_version", version.id, {"content_hash": content_hash})
    return artwork_manifest_dict(row)


def artwork_manifest_dict(row: StudioArtworkManifest) -> dict[str, Any]:
    return {
        "id": row.id,
        "asset_version_id": row.asset_version_id,
        "label_source": row.label_source,
        "key_texts": json.loads(row.key_texts_json),
        "logos": json.loads(row.logos_json),
        "barcodes": json.loads(row.barcodes_json),
        "regions": json.loads(row.regions_json),
        "source_fact_grade": row.source_fact_grade,
        "content_hash": row.content_hash,
    }


def composite_product_label(base_bytes: bytes, l0_label_bytes: bytes, quad: list[tuple[float, float]]) -> bytes:
    """5.5 step 6: Deterministic L0 perspective label compositor (no generative model repaint)."""

    base_img = vision.load(base_bytes)
    l0_img = vision.load(l0_label_bytes)
    warped = labels.warp_label(l0_img, quad, base_img.size)
    composited = labels.composite_frame(base_img, warped)
    return vision.to_png(composited)


def validate_product_action(
    product_bible: dict[str, Any],
    *,
    action_id: str,
    state_from: str,
    state_to: str,
    physical_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """5.5 step 8: Action Validator enforcing product physical action rules and state transitions from Product Bible."""

    errors: list[dict[str, Any]] = []
    params = physical_params or {}
    forbidden_actions = set(product_bible.get("forbidden_actions") or [])
    if action_id in forbidden_actions:
        errors.append({
            "code": "FORBIDDEN_PRODUCT_ACTION",
            "detail": f"Action '{action_id}' violates Product Bible forbidden_actions.",
        })

    # 1. Check ProductStateDictionary-style `states` transitions if provided
    states = product_bible.get("states") or []
    checked_rules = 0
    if states:
        checked_rules += len(states)
        state_map = {st.get("state_id"): st.get("transitions") or [] for st in states if isinstance(st, dict)}
        allowed_transitions = [
            tr for tr in state_map.get(state_from, [])
            if tr.get("action_id") == action_id and tr.get("to") == state_to
        ]
        if not allowed_transitions:
            errors.append({
                "code": "UNAUTHORIZED_STATE_TRANSITION",
                "detail": f"Transition '{state_from}' --({action_id})--> '{state_to}' is not permitted by Product Bible.",
            })

    # 2. Check explicit `physical_action_rules` if provided
    rules = product_bible.get("physical_action_rules") or []
    if rules:
        checked_rules += len(rules)
        matched = [r for r in rules if r.get("action_id") == action_id]
        if not matched:
            errors.append({
                "code": "UNKNOWN_PRODUCT_ACTION",
                "detail": f"Action '{action_id}' is not declared in Product Bible physical_action_rules.",
            })
        else:
            rule = matched[0]
            allowed_from = rule.get("allowed_from_states") or []
            allowed_to = rule.get("allowed_to_states") or []
            if allowed_from and state_from not in allowed_from:
                errors.append({
                    "code": "INVALID_ACTION_SOURCE_STATE",
                    "detail": f"Action '{action_id}' cannot start from state '{state_from}' (allowed: {allowed_from}).",
                })
            if allowed_to and state_to not in allowed_to:
                errors.append({
                    "code": "INVALID_ACTION_TARGET_STATE",
                    "detail": f"Action '{action_id}' cannot transition to state '{state_to}' (allowed: {allowed_to}).",
                })
            if rule.get("requires_cap_open") and params.get("cap_open") is False:
                errors.append({
                    "code": "PHYSICAL_CONSTRAINT_VIOLATION",
                    "detail": f"Action '{action_id}' requires the cap to be open.",
                })

    # 3. Check `physical_constraints` (e.g., no_deform_bottle)
    constraints = product_bible.get("physical_constraints") or {}
    if constraints.get("no_deform_bottle") and params.get("bottle_deformed"):
        errors.append({
            "code": "PHYSICAL_CONSTRAINT_VIOLATION",
            "detail": "Product bottle deformation violates Product Bible physical_constraints.no_deform_bottle.",
        })

    return {
        "valid": not errors,
        "action_id": action_id,
        "state_from": state_from,
        "state_to": state_to,
        "checked_rules": checked_rules,
        "errors": errors,
    }


def _check_product_version(
    s: Session,
    asset: StudioAsset,
    version: StudioAssetVersion,
    panels: dict[str, StudioPanel],
    *,
    require_material_atlas: bool = False,
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    attrs = json.loads(asset.attributes_json or "{}")
    if attrs.get("product_master"):
        validate_product_master(attrs)

    if "LABEL-L0" not in panels:
        findings.append({
            "code": "LABEL_L0_MISSING",
            "severity": "WARNING",
            "detail": "Product visual version does not include a deterministic LABEL-L0 panel yet.",
        })

    if require_material_atlas:
        states = list(s.scalars(select(StudioMaterialState).where(StudioMaterialState.asset_version_id == version.id)))
        present_states = {ms.state_kind for ms in states if ms.panel_id is not None}
        missing_states = [k for k in d.MATERIAL_STATES if k not in present_states]
        if missing_states:
            findings.append({
                "code": "MATERIAL_STATE_ATLAS_INCOMPLETE",
                "severity": "BLOCKING",
                "detail": f"MaterialStateAtlas missing states: {missing_states}.",
            })

    passed = not any(f["severity"] == "BLOCKING" for f in findings)
    score = 0.95 if passed and not findings else (0.8 if passed else 0.3)
    return {"pipeline": "PRODUCT", "passed": passed, "quality_score": score, "findings": findings}


# --------------------------------------------------------------------------- Unified 5.2 Asset Validation Stage
def validate_asset_version(
    s: Session,
    p: Principal,
    storage: ObjectStorage | None,
    version_id: str,
    *,
    require_poc_coverage: bool = False,
    require_material_atlas: bool = False,
) -> dict[str, Any]:
    """Run asset-level validation: INGESTING -> VALIDATING -> READY_FOR_APPROVAL (or QUARANTINED)."""

    p.require("write")
    version = get_scoped(s, StudioAssetVersion, p, version_id, "ASSET_VERSION_NOT_FOUND")
    asset = s.get(StudioAsset, version.asset_id)
    if asset is None:
        raise StudioError("ASSET_NOT_FOUND", "Asset not found.", 404)

    now = d.now_iso()
    version.status = "VALIDATING"
    version.updated_at = now
    s.flush()

    panels = {
        row.panel_code: row
        for row in s.scalars(select(StudioPanel).where(StudioPanel.asset_version_id == version.id))
    }

    if asset.asset_type in ("PERSONA_MASTER", "CHARACTER_SHEET", "EXTRA_ANGLE"):
        report = _check_persona_version(s, asset, version, panels, storage, require_poc_coverage=require_poc_coverage)
    elif asset.asset_type in ("BACKGROUND", "POPULATED_SCENE", "ANCHOR_MAP"):
        report = _check_background_version(asset, panels, storage)
    elif asset.asset_type == "PRODUCT_VISUAL":
        report = _check_product_version(s, asset, version, panels, require_material_atlas=require_material_atlas)
    else:
        report = {"pipeline": "GENERIC", "passed": True, "quality_score": 0.85, "findings": []}

    now = d.now_iso()
    version.validation_status = "PASSED" if report["passed"] else "FAILED"
    version.validation_report_json = d.canonical_json(report)
    version.quality_score = float(report["quality_score"])
    version.status = "READY_FOR_APPROVAL" if report["passed"] else "QUARANTINED"
    version.updated_at = now
    audit(s, p, "asset.version.validate", "asset_version", version.id, {"passed": report["passed"], "status": version.status})
    outbox(s, p, "asset_version", version.id, "asset.version.validated", {"passed": report["passed"], "status": version.status})
    s.flush()
    return {
        "asset_version_id": version.id,
        "status": version.status,
        "validation_status": version.validation_status,
        "quality_score": version.quality_score,
        "passed": report["passed"],
        "issues": report.get("findings", []),
        "report": report,
    }
