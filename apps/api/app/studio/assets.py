"""Versioned asset pipeline: uploads, ingestion, immutable versions, panels, reuse and impact."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.core import Principal, audit, get_scoped, outbox
from app.studio.errors import StudioError
from app.studio.models import (
    StudioArtworkManifest,
    StudioAsset,
    StudioAssetUsage,
    StudioAssetVersion,
    StudioCampaign,
    StudioImpactAnalysis,
    StudioMaterialState,
    StudioPanel,
    StudioRights,
    StudioUpload,
    StudioViewSet,
    StudioWorkOrder,
    StudioWorkOrderPanel,
)
from app.studio.pipelines import (
    artwork_manifest_dict,
    validate_asset_version,
    validate_background_separation,
)
from app.studio.storage import ObjectStorage

# Required Panel coverage per asset type (Sections 5.3, 5.4, 5.5).
PANEL_SPECS: dict[str, tuple[str, ...]] = {
    "PERSONA_MASTER": ("FRONT",),
    "CHARACTER_SHEET": ("CLOSE-FRONT", "CLOSE-LEFT", "CLOSE-RIGHT", "FULL-FRONT", "FULL-SIDE", "FULL-BACK", "HAND", "FOREARM", "OUTFIT"),
    "EXTRA_ANGLE": ("ANGLE",),
    "BACKGROUND": ("WIDE", "MEDIUM", "CLOSE", "LEFT_ANGLE", "RIGHT_ANGLE", "DETAIL"),
    "POPULATED_SCENE": ("WIDE", "MEDIUM", "CLOSE"),
    "ANCHOR_MAP": ("MAP",),
    "PRODUCT_VISUAL": ("FRONT", "BACK", "LEFT", "RIGHT", "TOP", "BOTTOM", "CAP", "DISPENSER", "LABEL-L0"),
    "BRAND_ASSET": ("MAIN",),
    "REFERENCE_UPLOAD": ("MAIN",),
}
VIEWSET_KIND = {
    "CHARACTER_SHEET": "CHARACTER_SHEET",
    "EXTRA_ANGLE": "EXTRA_ANGLE",
    "BACKGROUND": "BACKGROUND_ANGLES",
    "POPULATED_SCENE": "POPULATED_SCENE_ANGLES",
    "PRODUCT_VISUAL": "PRODUCT_MULTIVIEW",
}
ASSET_SPECIALIST_AGENT = {
    "PERSONA_MASTER": "A4",
    "CHARACTER_SHEET": "A4",
    "EXTRA_ANGLE": "A4",
    "BACKGROUND": "A5",
    "POPULATED_SCENE": "A5",
    "ANCHOR_MAP": "A5",
    "PRODUCT_VISUAL": "A6",
}
COMPAT_KEYS = (
    "sku", "brand", "packaging_revision", "artwork_version", "location", "anchor_map_version",
    "lighting", "camera_direction", "key_light_direction", "persona_identity_version", "outfit_version",
    "aspect", "angle",
)
UPLOAD_TTL = timedelta(minutes=30)
USABLE_FOR_REUSE = ("APPROVED", "LOCKED", "REFERENCED_BY_SHOT")


# --------------------------------------------------------------------------- serializers
def _j(text: str) -> Any:
    return json.loads(text)


def panel_dict(row: StudioPanel) -> dict[str, Any]:
    return {
        "id": row.id, "asset_version_id": row.asset_version_id, "panel_code": row.panel_code,
        "variant_no": row.variant_no, "content_hash": row.content_hash, "mime_type": row.mime_type,
        "width": row.width, "height": row.height, "alpha_channel": bool(row.alpha_channel),
        "size_bytes": row.size_bytes, "source_panel_id": row.source_panel_id,
        "generation_record_id": row.generation_record_id, "metadata": _j(row.metadata_json),
    }


def version_dict(row: StudioAssetVersion) -> dict[str, Any]:
    return {
        "id": row.id, "asset_id": row.asset_id, "version_no": row.version_no,
        "content_hash": row.content_hash, "manifest": _j(row.manifest_json),
        "source_type": row.source_type, "source_ref": row.source_ref,
        "parent_refs": _j(row.parent_refs_json), "status": row.status,
        "validation_status": row.validation_status, "validation_report": _j(row.validation_report_json or "{}"),
        "rights_status": row.rights_status, "quality_score": row.quality_score, "source_trust": row.source_trust,
        "created_by": row.created_by, "immutable_at": row.immutable_at,
    }


def asset_dict(row: StudioAsset) -> dict[str, Any]:
    return {
        "id": row.id, "asset_code": row.asset_code, "asset_type": row.asset_type, "name": row.name,
        "logical_key": row.logical_key, "campaign_id": row.campaign_id,
        "parent_asset_id": row.parent_asset_id, "current_version_id": row.current_version_id,
        "status": row.status, "semantic_role": row.semantic_role, "brand": row.brand, "sku": row.sku,
        "scene_occupancy": row.scene_occupancy, "attributes": _j(row.attributes_json),
        "created_by": row.created_by, "created_at": row.created_at,
    }


# --------------------------------------------------------------------------- uploads
def _signature(secret: str, upload_id: str, expires: str) -> str:
    return hmac.new(secret.encode(), f"{upload_id}.{expires}".encode(), hashlib.sha256).hexdigest()


def init_upload(s: Session, p: Principal, secret: str, *, filename: str, mime: str, size: int,
                purpose: dict[str, Any], campaign_id: str | None = None) -> dict[str, Any]:
    p.require("write")
    if mime not in d.ALLOWED_UPLOAD_MIME:
        raise StudioError("UNSUPPORTED_MIME", f"MIME {mime} is not allowed.", 422)
    if size <= 0 or size > d.MAX_UPLOAD_BYTES:
        raise StudioError("FILE_TOO_LARGE", "File size is outside the allowed range.", 422)
    if purpose.get("asset_id"):
        get_scoped(s, StudioAsset, p, purpose["asset_id"], "ASSET_NOT_FOUND")
    elif not purpose.get("attach_only"):
        if purpose.get("asset_type") not in d.ASSET_TYPES:
            raise StudioError("INVALID_ASSET_TYPE", f"asset_type must be one of {d.ASSET_TYPES}.", 422)
    if campaign_id:
        get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    now = d.now_iso()
    upload_id = d.new_id()
    expires = (datetime.now(timezone.utc) + UPLOAD_TTL).strftime("%Y-%m-%dT%H:%M:%SZ")
    key = f"workspaces/{p.workspace_id}/uploads/{upload_id}/{d.safe_filename(filename)}"
    s.add(StudioUpload(
        id=upload_id, workspace_id=p.workspace_id, campaign_id=campaign_id, filename=d.safe_filename(filename),
        declared_mime=mime, declared_size=size, purpose=d.canonical_json(purpose), status="INITIATED",
        storage_key=key, created_by=p.user_id, expires_at=expires, created_at=now, updated_at=now,
    ))
    audit(s, p, "upload.init", "upload", upload_id, {"size": size, "mime": mime})
    return {
        "upload_id": upload_id, "expires_at": expires,
        "upload_url": f"/api/studio/v1/uploads/{upload_id}/content?expires={expires}&sig={_signature(secret, upload_id, expires)}",
    }


def receive_upload_content(s: Session, storage: ObjectStorage, secret: str, upload_id: str,
                           expires: str, sig: str, data: bytes) -> dict[str, Any]:
    """Signed direct upload (the Studio equivalent of a presigned PUT). Bytes are stored unvalidated."""

    if not hmac.compare_digest(sig, _signature(secret, upload_id, expires)):
        raise StudioError("BAD_UPLOAD_SIGNATURE", "Upload URL signature is invalid.", 403)
    if expires < datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"):
        raise StudioError("UPLOAD_EXPIRED", "Upload URL expired.", 410)
    row = s.get(StudioUpload, upload_id)
    if row is None or row.status != "INITIATED":
        raise StudioError("UPLOAD_NOT_PENDING", "Upload is not awaiting content.", 409)
    if len(data) > d.MAX_UPLOAD_BYTES:
        raise StudioError("FILE_TOO_LARGE", "File exceeds the size limit.", 413)
    storage.put(row.storage_key, data)
    row.status = "UPLOADED"
    row.updated_at = d.now_iso()
    return {"upload_id": upload_id, "status": row.status, "size": len(data)}


def upload_dict(row: StudioUpload) -> dict[str, Any]:
    return {
        "id": row.id, "status": row.status, "filename": row.filename, "content_hash": row.content_hash,
        "error_code": row.error_code, "detail": _j(row.detail_json), "purpose": _j(row.purpose),
        "campaign_id": row.campaign_id, "created_at": row.created_at,
    }


def complete_upload(s: Session, p: Principal, storage: ObjectStorage, upload_id: str) -> dict[str, Any]:
    """Ingestion: sniff, decode-check, hash, dedupe; quarantine on failure; else create the version."""

    p.require("write")
    up = get_scoped(s, StudioUpload, p, upload_id, "UPLOAD_NOT_FOUND")
    if up.status in ("INGESTED", "QUARANTINED"):
        return upload_dict(up)
    if up.status != "UPLOADED":
        raise StudioError("UPLOAD_NOT_UPLOADED", "Upload content has not been received.", 409)
    data = storage.get(up.storage_key)
    try:
        info = d.validate_image_upload(data, up.declared_mime)
    except d.FileValidationError as error:
        quarantine_key = up.storage_key.replace("/uploads/", "/quarantine/", 1)
        storage.put(quarantine_key, data)
        storage.delete(up.storage_key)
        up.status, up.error_code, up.storage_key = "QUARANTINED", error.code, quarantine_key
        up.detail_json = d.canonical_json({"message": str(error)})
        up.updated_at = d.now_iso()
        audit(s, p, "upload.quarantined", "upload", up.id, {"code": error.code})
        return upload_dict(up)
    up.content_hash = d.sha256_bytes(data)
    purpose = _j(up.purpose)
    dup = s.scalar(select(StudioPanel).join(StudioAssetVersion, StudioAssetVersion.id == StudioPanel.asset_version_id)
                   .where(StudioAssetVersion.workspace_id == p.workspace_id, StudioPanel.content_hash == up.content_hash).limit(1))
    detail: dict[str, Any] = {**info, "size": len(data)}
    if dup is not None:
        detail["duplicate_of_version_id"] = dup.asset_version_id
    up.status, up.updated_at = "INGESTED", d.now_iso()
    if purpose.get("attach_only"):
        up.detail_json = d.canonical_json(detail)
        audit(s, p, "upload.ingested", "upload", up.id, {"attach_only": True})
        return upload_dict(up)
    if dup is not None and not purpose.get("allow_duplicate"):
        up.detail_json = d.canonical_json(detail)
        audit(s, p, "upload.duplicate", "upload", up.id, {"duplicate_of": dup.asset_version_id})
        return upload_dict(up)
    asset = None
    if purpose.get("asset_id"):
        asset = get_scoped(s, StudioAsset, p, purpose["asset_id"], "ASSET_NOT_FOUND")
    elif purpose.get("asset_type") in d.ASSET_TYPES:
        asset = create_asset(
            s, p, asset_type=purpose["asset_type"], name=purpose.get("name") or up.filename,
            logical_key=purpose.get("logical_key"), campaign_id=up.campaign_id,
            parent_asset_id=purpose.get("parent_asset_id"), attributes=purpose.get("attributes") or {},
            semantic_role=purpose.get("semantic_role"), brand=purpose.get("brand"), sku=purpose.get("sku"),
            scene_occupancy=purpose.get("scene_occupancy") or "UNSPECIFIED",
        )
    version = create_version(
        s, p, storage, asset=asset,
        panels=[{"panel_code": purpose.get("panel_code") or PANEL_SPECS[asset.asset_type][0], "storage_key": up.storage_key,
                 "content_hash": up.content_hash, "info": info, "size": len(data)}],
        source_type="UPLOAD", source_ref=up.id, parent_refs=purpose.get("parent_refs") or [],
        rights=purpose.get("rights"), compat=purpose.get("compat"), material_panels=purpose.get("material_states"),
        source_trust=float(purpose.get("source_trust", 0.9)),
    )
    detail.update({"asset_id": asset.id, "asset_version_id": version["id"]})
    up.detail_json = d.canonical_json(detail)
    return upload_dict(up)


# --------------------------------------------------------------------------- assets & versions
def create_asset(s: Session, p: Principal, *, asset_type: str, name: str, logical_key: str | None = None,
                 campaign_id: str | None = None, parent_asset_id: str | None = None,
                 attributes: dict[str, Any] | None = None, semantic_role: str | None = None,
                 brand: str | None = None, sku: str | None = None, scene_occupancy: str = "UNSPECIFIED") -> StudioAsset:
    p.require("write")
    if asset_type not in d.ASSET_TYPES:
        raise StudioError("INVALID_ASSET_TYPE", f"asset_type must be one of {d.ASSET_TYPES}.", 422)
    if scene_occupancy not in d.SCENE_OCCUPANCIES:
        raise StudioError("INVALID_SCENE_OCCUPANCY", f"scene_occupancy must be one of {d.SCENE_OCCUPANCIES}.", 422)
    resolved_occupancy = validate_background_separation(asset_type, scene_occupancy)
    if campaign_id:
        get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    if parent_asset_id:
        get_scoped(s, StudioAsset, p, parent_asset_id, "ASSET_NOT_FOUND")
    prefix = d.ASSET_PREFIX[asset_type]
    count = s.scalar(select(func.count()).select_from(StudioAsset).where(
        StudioAsset.workspace_id == p.workspace_id, StudioAsset.asset_type == asset_type)) or 0
    now = d.now_iso()
    row = StudioAsset(
        id=d.new_id(), workspace_id=p.workspace_id, campaign_id=campaign_id, asset_code=f"{prefix}-{count + 1:03d}",
        asset_type=asset_type, name=name, logical_key=logical_key or name.lower().replace(" ", "-"),
        parent_asset_id=parent_asset_id, status="ACTIVE", semantic_role=semantic_role, brand=brand, sku=sku,
        scene_occupancy=resolved_occupancy, attributes_json=d.canonical_json(attributes or {}),
        created_by=p.user_id, created_at=now, updated_at=now,
    )
    s.add(row)
    s.flush()
    audit(s, p, "asset.create", "asset", row.id, {"type": asset_type, "code": row.asset_code})
    outbox(s, p, "asset", row.id, "asset.created", {"asset_type": asset_type})
    return row


def _resolve_parent_refs(s: Session, p: Principal, refs: list[dict[str, str]]) -> list[dict[str, str]]:
    resolved = []
    for ref in refs:
        version = get_scoped(s, StudioAssetVersion, p, ref["version_id"], "ASSET_VERSION_NOT_FOUND")
        if ref.get("asset_id") and ref["asset_id"] != version.asset_id:
            raise StudioError("PARENT_REF_MISMATCH", "Parent ref asset/version mismatch.", 422)
        resolved.append({"asset_id": version.asset_id, "version_id": version.id, "content_hash": version.content_hash})
    return sorted(resolved, key=lambda r: (r["asset_id"], r["version_id"]))


def create_version(s: Session, p: Principal, storage: ObjectStorage | None, *, asset: StudioAsset,
                   panels: list[dict[str, Any]], source_type: str, source_ref: str | None,
                   parent_refs: list[dict[str, str]] | None = None, rights: dict[str, Any] | None = None,
                   compat: dict[str, Any] | None = None, base_version: StudioAssetVersion | None = None,
                   material_panels: dict[str, str] | None = None, generation_record_ids: dict[str, str] | None = None,
                   source_trust: float = 0.85, auto_validate: bool = True) -> dict[str, Any]:
    """Create the next immutable version. ``panels`` carry new blobs; ``base_version`` panels are carried over."""

    p.require("write")
    carried: list[StudioPanel] = []
    if base_version is not None:
        new_codes = {pn["panel_code"] for pn in panels}
        carried = [x for x in s.scalars(select(StudioPanel).where(StudioPanel.asset_version_id == base_version.id)) if x.panel_code not in new_codes]
    parents = _resolve_parent_refs(s, p, parent_refs if parent_refs is not None else (_j(base_version.parent_refs_json) if base_version else []))
    base_manifest = _j(base_version.manifest_json) if base_version else {}
    compat_final = {k: v for k, v in {**base_manifest.get("compat", {}), **(compat or {})}.items() if k in COMPAT_KEYS}
    entries = [(pn["panel_code"], pn["content_hash"]) for pn in panels] + [(c.panel_code, c.content_hash) for c in carried]
    if len({code for code, _ in entries}) != len(entries):
        raise StudioError("DUPLICATE_PANEL_CODE", "A panel code appears twice in one version.", 422)
    content_hash = d.hash_json({"asset_type": asset.asset_type, "parents": [x["version_id"] for x in parents],
                                "panels": sorted(entries), "compat": compat_final})
    existing = s.scalar(select(StudioAssetVersion).where(StudioAssetVersion.asset_id == asset.id,
                                                          StudioAssetVersion.content_hash == content_hash))
    if existing is not None:
        return version_dict(existing)
    version_no = (s.scalar(select(func.max(StudioAssetVersion.version_no)).where(StudioAssetVersion.asset_id == asset.id)) or 0) + 1
    version_id = d.new_id()
    now = d.now_iso()
    required = list(PANEL_SPECS[asset.asset_type])
    present = {code for code, _ in entries}
    # Build every immutable value first: the version row is inserted once, with its final manifest.
    rows: dict[str, StudioPanel] = {}
    for pn in panels:
        info = pn["info"]
        key = f"workspaces/{p.workspace_id}/campaigns/{asset.campaign_id or 'none'}/assets/{asset.id}/versions/{version_id}/{pn['panel_code']}-{pn['storage_key'].rsplit('/', 1)[-1]}"
        if storage is not None and pn["storage_key"] != key:
            storage.put(key, storage.get(pn["storage_key"]))
        rows[pn["panel_code"]] = StudioPanel(
            id=d.new_id(), asset_version_id=version_id, panel_code=pn["panel_code"], variant_no=1, storage_key=key,
            content_hash=pn["content_hash"], mime_type=info["mime"], width=info["width"], height=info["height"],
            alpha_channel=int(info["alpha"]), size_bytes=pn["size"], generation_record_id=(generation_record_ids or {}).get(pn["panel_code"]),
            metadata_json=d.canonical_json(pn.get("metadata") or {}), created_at=now, updated_at=now,
        )
    for old in carried:
        rows[old.panel_code] = StudioPanel(
            id=d.new_id(), asset_version_id=version_id, panel_code=old.panel_code, variant_no=old.variant_no,
            storage_key=old.storage_key, content_hash=old.content_hash, mime_type=old.mime_type, width=old.width,
            height=old.height, alpha_channel=old.alpha_channel, size_bytes=old.size_bytes, source_panel_id=old.id,
            generation_record_id=old.generation_record_id, metadata_json=old.metadata_json, created_at=now, updated_at=now,
        )
    material, material_rows = _material_states(s, asset, version_id, rows, material_panels or {}, base_version, now)
    rights_values, rights_status = _rights_values(s, p, base_version, rights)
    coverage = {"required": required, "present": sorted(present), "missing": [c for c in required if c not in present]}
    manifest = d.canonical_json({
        "asset_id": asset.id, "asset_type": asset.asset_type, "version_id": version_id, "version_no": version_no,
        "parent_refs": parents, "compat": compat_final, "coverage": coverage, "material_states": material,
        "panel_manifest": [{"panel_code": c, "panel_id": r.id, "content_hash": r.content_hash,
                            "generation_record_id": r.generation_record_id, "status": "VALIDATED"} for c, r in sorted(rows.items())],
        "rights_status": rights_status, "validation_status": "PASSED",
    })
    version = StudioAssetVersion(
        id=version_id, workspace_id=p.workspace_id, asset_id=asset.id, version_no=version_no, content_hash=content_hash,
        manifest_json=manifest, source_type=source_type, source_ref=source_ref, parent_refs_json=d.canonical_json(parents),
        status="INGESTING", validation_status="PENDING", validation_report_json="{}", rights_status=rights_status,
        quality_score=None, source_trust=source_trust, created_by=p.user_id,
        immutable_at=now, created_at=now, updated_at=now,
    )
    s.add(version)
    s.flush()
    s.add_all(rows.values())
    s.flush()
    viewset_kind = VIEWSET_KIND.get(asset.asset_type)
    if viewset_kind:
        s.add(StudioViewSet(id=d.new_id(), asset_version_id=version_id, kind=viewset_kind,
                            required_panel_codes_json=d.canonical_json(required), created_at=now, updated_at=now))
    s.add_all(material_rows)
    s.add(StudioRights(id=d.new_id(), workspace_id=p.workspace_id, asset_version_id=version_id, created_at=now, updated_at=now, **rights_values))
    previous = s.get(StudioAssetVersion, asset.current_version_id) if asset.current_version_id else None
    asset.current_version_id = version_id
    asset.updated_at = now
    if previous is not None and previous.status not in ("LOCKED", "APPROVED", "REFERENCED_BY_SHOT"):
        _set_status(s, previous, "SUPERSEDED")
    if previous is not None:
        _impact_analysis(s, p, asset, previous, version)
    audit(s, p, "asset.version.create", "asset_version", version_id, {"asset_id": asset.id, "version_no": version_no, "hash": content_hash})
    outbox(s, p, "asset_version", version_id, "asset.version.created", {"asset_id": asset.id, "version_no": version_no})
    s.flush()
    if auto_validate:
        validate_asset_version(s, p, storage, version_id)
        s.refresh(version)
    return version_dict(version)


def _set_status(s: Session, version: StudioAssetVersion, status: str) -> None:
    """Status/pointer columns are the only mutable parts of a version; core content is trigger-protected."""

    version.status = status
    version.updated_at = d.now_iso()


def _material_states(s: Session, asset: StudioAsset, version_id: str, rows: dict[str, StudioPanel],
                     mapping: dict[str, str], base: StudioAssetVersion | None, now: str) -> tuple[dict[str, Any], list[StudioMaterialState]]:
    if asset.asset_type != "PRODUCT_VISUAL":
        return {}, []
    base_map: dict[str, str] = {}
    if base is not None:
        for ms in s.scalars(select(StudioMaterialState).where(StudioMaterialState.asset_version_id == base.id)):
            old = s.get(StudioPanel, ms.panel_id) if ms.panel_id else None
            if old is not None:
                base_map[ms.state_kind] = old.panel_code
    result: dict[str, Any] = {}
    out: list[StudioMaterialState] = []
    for kind in d.MATERIAL_STATES:
        code = mapping.get(kind) or base_map.get(kind)
        if code is not None and code not in rows:
            raise StudioError("MATERIAL_PANEL_MISSING", f"Panel {code} for state {kind} not in version.", 422)
        out.append(StudioMaterialState(id=d.new_id(), asset_version_id=version_id, state_kind=kind,
                                       panel_id=rows[code].id if code else None, created_at=now, updated_at=now))
        result[kind] = {"panel_code": code, "content_hash": rows[code].content_hash if code else None}
    hashes = [v["content_hash"] for v in result.values() if v["content_hash"]]
    if len(set(hashes)) != len(hashes):
        raise StudioError("MATERIAL_STATES_NOT_INDEPENDENT", "Each MaterialState needs its own distinct image.", 422)
    return result, out


def _rights_values(s: Session, p: Principal, base: StudioAssetVersion | None, rights: dict[str, Any] | None) -> tuple[dict[str, Any], str]:
    if rights is None and base is not None:
        old = s.scalar(select(StudioRights).where(StudioRights.asset_version_id == base.id))
        rights = None if old is None else {
            "source": old.source, "owner": old.owner, "license_type": old.license_type,
            "allowed_use": _j(old.allowed_use_json), "territory": _j(old.territory_json),
            "expires_at": old.expires_at, "evidence_uri": old.evidence_uri, "status": old.status, "reviewed_by": old.reviewed_by,
        }
    rights = rights or {}
    status = rights.get("status") or "UNKNOWN"
    if status not in d.RIGHTS_STATUSES:
        raise StudioError("INVALID_RIGHTS_STATUS", f"rights.status must be one of {d.RIGHTS_STATUSES}.", 422)
    if status == "CLEARED" and rights.get("reviewed_by") is None:
        status = "PENDING"  # clearing is a human review act; an uploader cannot declare it
    values = {
        "source": rights.get("source") or "UPLOAD", "owner": rights.get("owner") or "UNKNOWN",
        "license_type": rights.get("license_type") or "UNKNOWN", "allowed_use_json": d.canonical_json(rights.get("allowed_use") or []),
        "territory_json": d.canonical_json(rights.get("territory") or []), "expires_at": rights.get("expires_at"),
        "evidence_uri": rights.get("evidence_uri"), "reviewed_by": rights.get("reviewed_by"), "status": status,
        "workspace_id": p.workspace_id,
    }
    values.pop("workspace_id")
    return values, status


def set_rights(s: Session, p: Principal, version_id: str, *, status: str, owner: str | None = None,
               license_type: str | None = None, allowed_use: list[str] | None = None,
               territory: list[str] | None = None, expires_at: str | None = None, evidence_uri: str | None = None) -> dict[str, Any]:
    """Rights review is a reviewer/owner act and never the producer's."""

    p.require("gate_approve")
    version = get_scoped(s, StudioAssetVersion, p, version_id, "ASSET_VERSION_NOT_FOUND")
    if version.created_by == p.user_id:
        raise StudioError("SELF_APPROVAL_FORBIDDEN", "Producers cannot clear rights for their own asset.", 403)
    if status not in d.RIGHTS_STATUSES:
        raise StudioError("INVALID_RIGHTS_STATUS", f"status must be one of {d.RIGHTS_STATUSES}.", 422)
    if status == "CLEARED" and not (allowed_use and evidence_uri):
        raise StudioError("RIGHTS_EVIDENCE_REQUIRED", "CLEARED needs allowed_use and evidence_uri.", 422)
    row = s.scalar(select(StudioRights).where(StudioRights.asset_version_id == version_id))
    now = d.now_iso()
    for field, value in (("owner", owner), ("license_type", license_type), ("expires_at", expires_at), ("evidence_uri", evidence_uri)):
        if value is not None:
            setattr(row, field, value)
    if allowed_use is not None:
        row.allowed_use_json = d.canonical_json(allowed_use)
    if territory is not None:
        row.territory_json = d.canonical_json(territory)
    row.status, row.reviewed_by, row.updated_at = status, p.user_id, now
    version.rights_status, version.updated_at = status, now
    audit(s, p, "rights.set", "asset_version", version_id, {"status": status})
    outbox(s, p, "asset_version", version_id, "asset.rights.changed", {"status": status})
    return {"asset_version_id": version_id, "rights_status": status}


# --------------------------------------------------------------------------- usage & impact
def record_usage(s: Session, p: Principal, version_id: str, consumer_type: str, consumer_id: str,
                 role: str, panel_id: str | None = None) -> None:
    version = get_scoped(s, StudioAssetVersion, p, version_id, "ASSET_VERSION_NOT_FOUND")
    exists = s.scalar(select(StudioAssetUsage).where(
        StudioAssetUsage.asset_version_id == version.id, StudioAssetUsage.consumer_type == consumer_type,
        StudioAssetUsage.consumer_id == consumer_id, StudioAssetUsage.reference_role == role))
    if exists is None:
        now = d.now_iso()
        s.add(StudioAssetUsage(id=d.new_id(), workspace_id=p.workspace_id, asset_version_id=version.id, panel_id=panel_id,
                               consumer_type=consumer_type, consumer_id=consumer_id, reference_role=role,
                               status="CURRENT", created_at=now, updated_at=now))
    if consumer_type in ("SHOT", "SHOT_PACKAGE") and version.status == "LOCKED":
        _set_status(s, version, "REFERENCED_BY_SHOT")


def _impact_analysis(s: Session, p: Principal, asset: StudioAsset, old: StudioAssetVersion, new: StudioAssetVersion) -> None:
    """New parent version never edits old consumers; it records impact and flags pending ones stale."""

    usages = list(s.scalars(select(StudioAssetUsage).where(StudioAssetUsage.asset_version_id == old.id)))
    affected = []
    now = d.now_iso()
    for usage in usages:
        stale = usage.consumer_type != "GENERATION_RECORD"
        if stale:
            usage.status, usage.updated_at = "STALE_REFERENCE", now
        affected.append({"consumer_type": usage.consumer_type, "consumer_id": usage.consumer_id,
                         "role": usage.reference_role, "action": "STALE_REFERENCE" if stale else "PRESERVED"})
    s.add(StudioImpactAnalysis(id=d.new_id(), workspace_id=p.workspace_id, asset_id=asset.id, old_version_id=old.id,
                               new_version_id=new.id, affected_json=d.canonical_json(affected), created_at=now, updated_at=now))
    if affected:
        outbox(s, p, "asset", asset.id, "asset.impact.detected", {"old": old.id, "new": new.id, "affected": len(affected)})


def list_usages(s: Session, p: Principal, asset_id: str) -> list[dict[str, Any]]:
    p.require("read")
    asset = get_scoped(s, StudioAsset, p, asset_id, "ASSET_NOT_FOUND")
    rows = s.execute(select(StudioAssetUsage, StudioAssetVersion).join(
        StudioAssetVersion, StudioAssetVersion.id == StudioAssetUsage.asset_version_id).where(
        StudioAssetVersion.asset_id == asset.id)).all()
    return [{"asset_version_id": u.asset_version_id, "version_no": v.version_no, "consumer_type": u.consumer_type,
             "consumer_id": u.consumer_id, "reference_role": u.reference_role, "status": u.status} for u, v in rows]


def list_impacts(s: Session, p: Principal, asset_id: str) -> list[dict[str, Any]]:
    p.require("read")
    asset = get_scoped(s, StudioAsset, p, asset_id, "ASSET_NOT_FOUND")
    return [{"id": r.id, "old_version_id": r.old_version_id, "new_version_id": r.new_version_id, "affected": _j(r.affected_json)}
            for r in s.scalars(select(StudioImpactAnalysis).where(StudioImpactAnalysis.asset_id == asset.id))]


# --------------------------------------------------------------------------- reads
def list_assets(s: Session, p: Principal, *, asset_type: str | None = None, campaign_id: str | None = None,
                cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
    p.require("read")
    query = select(StudioAsset).where(StudioAsset.workspace_id == p.workspace_id).order_by(StudioAsset.created_at, StudioAsset.id)
    if asset_type:
        query = query.where(StudioAsset.asset_type == asset_type)
    if campaign_id:
        query = query.where(StudioAsset.campaign_id == campaign_id)
    if cursor:
        query = query.where(StudioAsset.created_at + "|" + StudioAsset.id > cursor)
    rows = list(s.scalars(query.limit(limit + 1)))
    page = rows[:limit]
    return {"items": [asset_dict(r) for r in page],
            "next_cursor": f"{page[-1].created_at}|{page[-1].id}" if len(rows) > limit else None}


def get_asset(s: Session, p: Principal, asset_id: str) -> dict[str, Any]:
    p.require("read")
    asset = get_scoped(s, StudioAsset, p, asset_id, "ASSET_NOT_FOUND")
    versions = list(s.scalars(select(StudioAssetVersion).where(StudioAssetVersion.asset_id == asset.id).order_by(StudioAssetVersion.version_no)))
    return {**asset_dict(asset), "versions": [version_dict(v) for v in versions]}


def get_version(s: Session, p: Principal, asset_id: str, version_id: str) -> dict[str, Any]:
    p.require("read")
    version = get_scoped(s, StudioAssetVersion, p, version_id, "ASSET_VERSION_NOT_FOUND")
    if version.asset_id != asset_id:
        raise StudioError("ASSET_VERSION_NOT_FOUND", "Not found.", 404)
    rights = s.scalar(select(StudioRights).where(StudioRights.asset_version_id == version.id))
    artwork = s.scalar(select(StudioArtworkManifest).where(StudioArtworkManifest.asset_version_id == version.id))
    panels = [panel_dict(x) for x in s.scalars(select(StudioPanel).where(StudioPanel.asset_version_id == version.id).order_by(StudioPanel.panel_code))]
    states = [{"state_kind": m.state_kind, "panel_id": m.panel_id} for m in s.scalars(select(StudioMaterialState).where(StudioMaterialState.asset_version_id == version.id))]
    viewsets = [{"kind": v.kind, "required_panel_codes": _j(v.required_panel_codes_json)} for v in s.scalars(select(StudioViewSet).where(StudioViewSet.asset_version_id == version.id))]
    return {**version_dict(version), "panels": panels, "material_states": states, "view_sets": viewsets,
            "artwork_manifest": artwork_manifest_dict(artwork) if artwork is not None else None,
            "rights": None if rights is None else {"status": rights.status, "owner": rights.owner, "license_type": rights.license_type,
                                                    "allowed_use": _j(rights.allowed_use_json), "territory": _j(rights.territory_json),
                                                    "expires_at": rights.expires_at, "evidence_uri": rights.evidence_uri, "reviewed_by": rights.reviewed_by},
            "provenance": {"source_type": version.source_type, "source_ref": version.source_ref, "created_by": version.created_by,
                           "content_hash": version.content_hash}}


def read_panel_bytes(s: Session, p: Principal, storage: ObjectStorage, panel_id: str) -> tuple[bytes, str]:
    p.require("read")
    panel = s.get(StudioPanel, panel_id)
    version = s.get(StudioAssetVersion, panel.asset_version_id) if panel else None
    if panel is None or version is None or version.workspace_id != p.workspace_id:
        raise StudioError("PANEL_NOT_FOUND", "Not found.", 404)
    data = storage.get(panel.storage_key)
    if d.sha256_bytes(data) != panel.content_hash:
        raise StudioError("PANEL_HASH_MISMATCH", "Stored bytes no longer match the recorded hash.", 500)
    return data, panel.mime_type


def snapshot_reference(s: Session, p: Principal, version_id: str, panel_code: str | None = None, *, require_locked: bool = True) -> dict[str, Any]:
    """Resolve an exact, hash-pinned reference. Never resolves 'latest'."""

    version = get_scoped(s, StudioAssetVersion, p, version_id, "ASSET_VERSION_NOT_FOUND")
    if require_locked and version.status not in ("LOCKED", "REFERENCED_BY_SHOT"):
        raise StudioError("ASSET_VERSION_NOT_LOCKED", "Reference asset version is not locked.", 409, asset_version_id=version_id)
    ref: dict[str, Any] = {"asset_id": version.asset_id, "asset_version_id": version.id, "content_hash": version.content_hash,
                           "version_no": version.version_no}
    if panel_code:
        panel = s.scalar(select(StudioPanel).where(StudioPanel.asset_version_id == version.id, StudioPanel.panel_code == panel_code))
        if panel is None:
            raise StudioError("PANEL_NOT_IN_VERSION", f"Panel {panel_code} not in this version.", 422)
        ref.update({"panel_id": panel.id, "panel_code": panel_code, "panel_hash": panel.content_hash})
    return ref


# --------------------------------------------------------------------------- work orders & reuse
def create_work_order(s: Session, p: Principal, *, campaign_id: str, asset_type: str, operation: str,
                      requirements: dict[str, Any] | None = None, asset_id: str | None = None,
                      required_panels: list[str] | None = None, input_refs: list[dict[str, str]] | None = None,
                      reuse_policy: str = "RULES", prompt_review_policy: str = "REVIEW_REQUIRED",
                      generation_profile_id: str | None = None, acceptance_policy_id: str | None = None,
                      budget_reservation: dict[str, Any] | None = None, depends_on: list[str] | None = None,
                      specialist_agent: str | None = None, idempotency_key: str | None = None) -> dict[str, Any]:
    p.require("write")
    get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    if asset_type not in d.ASSET_TYPES:
        raise StudioError("INVALID_ASSET_TYPE", f"asset_type must be one of {d.ASSET_TYPES}.", 422)
    if operation not in d.WORK_ORDER_OPERATIONS:
        raise StudioError("INVALID_OPERATION", f"operation must be one of {d.WORK_ORDER_OPERATIONS}.", 422)
    if prompt_review_policy not in d.PROMPT_REVIEW_POLICIES:
        raise StudioError("INVALID_REVIEW_POLICY", f"prompt_review_policy must be one of {d.PROMPT_REVIEW_POLICIES}.", 422)
    if idempotency_key:
        prior = s.scalar(select(StudioWorkOrder).where(StudioWorkOrder.workspace_id == p.workspace_id, StudioWorkOrder.idempotency_key == idempotency_key))
        if prior is not None:
            return work_order_dict(s, prior)
    if asset_id:
        asset = get_scoped(s, StudioAsset, p, asset_id, "ASSET_NOT_FOUND")
        if asset.asset_type != asset_type:
            raise StudioError("ASSET_TYPE_MISMATCH", "Asset type differs from work order type.", 422)
    for dep_id in depends_on or []:
        get_scoped(s, StudioWorkOrder, p, dep_id, "DEPENDENCY_WORK_ORDER_NOT_FOUND")
    resolved_inputs = _resolve_parent_refs(s, p, input_refs or [])
    requirements = dict(requirements or {})
    if resolved_inputs and not requirements.get("parent_refs"):
        requirements["parent_refs"] = resolved_inputs
    codes = required_panels or requirements.get("panels") or list(PANEL_SPECS[asset_type])
    agent = specialist_agent or ASSET_SPECIALIST_AGENT.get(asset_type)
    now = d.now_iso()
    wo = StudioWorkOrder(
        id=d.new_id(), workspace_id=p.workspace_id, campaign_id=campaign_id, asset_id=asset_id,
        asset_type=asset_type, operation=operation, status="REQUESTED",
        requirements_json=d.canonical_json(requirements), input_refs_json=d.canonical_json(resolved_inputs),
        reuse_policy=reuse_policy, review_policy=prompt_review_policy,
        generation_profile_id=generation_profile_id, acceptance_policy_id=acceptance_policy_id,
        budget_reservation_json=d.canonical_json(budget_reservation) if budget_reservation is not None else None,
        depends_on_json=d.canonical_json(list(depends_on or [])), specialist_agent=agent,
        requested_by=p.user_id, idempotency_key=idempotency_key, created_at=now, updated_at=now,
    )
    s.add(wo)
    s.flush()
    for code in codes:
        s.add(StudioWorkOrderPanel(id=d.new_id(), work_order_id=wo.id, panel_code=code, required=1, status="MISSING", created_at=now, updated_at=now))
    audit(s, p, "work_order.create", "work_order", wo.id, {"type": asset_type, "operation": operation, "specialist_agent": agent})
    outbox(s, p, "work_order", wo.id, "work_order.created", {"asset_type": asset_type, "panels": codes, "specialist_agent": agent})
    s.flush()
    return work_order_dict(s, wo)


def work_order_dict(s: Session, wo: StudioWorkOrder) -> dict[str, Any]:
    panels = list(s.scalars(select(StudioWorkOrderPanel).where(StudioWorkOrderPanel.work_order_id == wo.id).order_by(StudioWorkOrderPanel.panel_code)))
    return {
        "id": wo.id, "campaign_id": wo.campaign_id, "asset_id": wo.asset_id, "asset_type": wo.asset_type,
        "operation": wo.operation, "status": wo.status, "requirements": _j(wo.requirements_json),
        "required_panels": [x.panel_code for x in panels if x.required],
        "input_refs": _j(wo.input_refs_json or "[]"),
        "reuse_policy": wo.reuse_policy, "prompt_review_policy": wo.review_policy,
        "generation_profile_id": wo.generation_profile_id, "acceptance_policy_id": wo.acceptance_policy_id,
        "budget_reservation": _j(wo.budget_reservation_json) if wo.budget_reservation_json else None,
        "depends_on": _j(wo.depends_on_json or "[]"), "specialist_agent": wo.specialist_agent,
        "reuse_result": wo.reuse_result, "reuse_detail": _j(wo.reuse_detail_json) if wo.reuse_detail_json else None,
        "chosen_version_id": wo.chosen_version_id, "requested_by": wo.requested_by,
        "panels": [{"panel_code": x.panel_code, "required": bool(x.required), "status": x.status,
                    "selected_panel_id": x.selected_panel_id, "failure_reason": x.failure_reason} for x in panels],
    }


def get_work_order(s: Session, p: Principal, work_order_id: str) -> dict[str, Any]:
    p.require("read")
    return work_order_dict(s, get_scoped(s, StudioWorkOrder, p, work_order_id, "WORK_ORDER_NOT_FOUND"))


def list_work_orders(s: Session, p: Principal, campaign_id: str | None = None) -> list[dict[str, Any]]:
    p.require("read")
    query = select(StudioWorkOrder).where(StudioWorkOrder.workspace_id == p.workspace_id).order_by(StudioWorkOrder.created_at.desc())
    if campaign_id:
        query = query.where(StudioWorkOrder.campaign_id == campaign_id)
    return [work_order_dict(s, wo) for wo in s.scalars(query)]


def _rights_cover(rights: StudioRights | None, use: str | None, territory: str | None, today: str) -> str | None:
    if rights is None or rights.status != "CLEARED":
        return "RIGHTS_NOT_CLEARED"
    if rights.expires_at and rights.expires_at < today:
        return "RIGHTS_EXPIRED"
    allowed = _j(rights.allowed_use_json)
    if use and use not in allowed:
        return "USE_NOT_COVERED"
    terr = _j(rights.territory_json)
    if territory and terr and territory not in terr and "WORLDWIDE" not in terr:
        return "TERRITORY_NOT_COVERED"
    return None


def _score_candidate(
    *,
    asset: StudioAsset,
    version: StudioAssetVersion,
    wo: StudioWorkOrder,
    req: dict[str, Any],
    covered: list[str],
    needed: set[str],
    reasons: list[str],
    panels: list[StudioPanel],
) -> tuple[float, dict[str, float]]:
    """5.7 9-dimension scoring for Asset Reuse Engine."""

    dims: dict[str, float] = {}
    # 1. asset_type / semantic_role
    want_role = req.get("semantic_role")
    dims["type_and_role"] = 1.0 if (not want_role or asset.semantic_role == want_role) else 0.4
    # 2. campaign / brand / SKU / persona / scene scope
    scope_hits = 0
    scope_total = 1
    if not asset.campaign_id or asset.campaign_id == wo.campaign_id:
        scope_hits += 1
    for field in ("brand", "sku"):
        if req.get(field):
            scope_total += 1
            if getattr(asset, field) == req[field]:
                scope_hits += 1
    dims["scope_match"] = round(scope_hits / scope_total, 3)
    # 3. version status & lock status
    dims["lock_status"] = 1.0 if version.status in ("LOCKED", "REFERENCED_BY_SHOT") else (0.75 if version.status == "APPROVED" else 0.0)
    # 4. panel coverage
    dims["panel_coverage"] = round(len(covered) / max(len(needed), 1), 3)
    # 5. rights status & expiry
    dims["rights"] = 0.0 if any(r.startswith("RIGHTS_") or r.endswith("_NOT_COVERED") for r in reasons) else 1.0
    # 6. aspect / dimensions / angle
    want_aspect = req.get("aspect")
    if want_aspect and panels:
        try:
            aw, ah = (int(x) for x in str(want_aspect).split(":"))
            ratio_target = aw / max(ah, 1)
            matched = sum(1 for pn in panels if abs((pn.width / max(pn.height, 1)) - ratio_target) <= 0.15)
            dims["aspect_geometry"] = round(matched / len(panels), 3)
        except Exception:
            dims["aspect_geometry"] = 0.5
    else:
        dims["aspect_geometry"] = 1.0
    # 7. quality score
    dims["quality_score"] = round(float(version.quality_score if version.quality_score is not None else 0.85), 3)
    # 8. version compatibility
    dims["version_compatibility"] = 0.0 if any(r == "PARENT_MISMATCH" or r.startswith("COMPAT_") for r in reasons) else 1.0
    # 9. source trust
    dims["source_trust"] = round(float(version.source_trust if version.source_trust is not None else 0.8), 3)

    total = round(sum(dims.values()) / len(dims), 4)
    return total, dims


def reuse_check(s: Session, p: Principal, work_order_id: str) -> dict[str, Any]:
    """5.7 Multi-dimensional Asset Reuse Engine (REUSE_FULL / REUSE_PARTIAL / REJECT_INCOMPATIBLE / ASK_USER)."""

    p.require("write")
    wo = get_scoped(s, StudioWorkOrder, p, work_order_id, "WORK_ORDER_NOT_FOUND")
    req = _j(wo.requirements_json)
    wo_panels = list(s.scalars(select(StudioWorkOrderPanel).where(StudioWorkOrderPanel.work_order_id == wo.id)))
    needed = {x.panel_code for x in wo_panels if x.required}
    wanted_parents = sorted(r["version_id"] for r in (req.get("parent_refs") or []))
    today = d.now_iso()[:10]
    candidates = list(s.scalars(select(StudioAssetVersion).join(StudioAsset, StudioAsset.id == StudioAssetVersion.asset_id).where(
        StudioAsset.workspace_id == p.workspace_id, StudioAsset.asset_type == wo.asset_type,
        *([StudioAsset.id == wo.asset_id] if wo.asset_id else []))))
    evaluated: list[dict[str, Any]] = []
    for v in candidates:
        manifest = _j(v.manifest_json)
        reasons: list[str] = []
        asset = s.get(StudioAsset, v.asset_id)
        if asset.campaign_id and asset.campaign_id != wo.campaign_id:
            reasons.append("CAMPAIGN_SCOPE")
        if req.get("semantic_role") and asset.semantic_role and asset.semantic_role != req["semantic_role"]:
            reasons.append("SEMANTIC_ROLE_MISMATCH")
        if req.get("brand") and asset.brand and asset.brand != req["brand"]:
            reasons.append("BRAND_MISMATCH")
        if req.get("sku") and asset.sku and asset.sku != req["sku"]:
            reasons.append("SKU_MISMATCH")
        if v.status not in USABLE_FOR_REUSE:
            reasons.append(f"STATUS_{v.status}")
        if v.validation_status != "PASSED":
            reasons.append("QA_NOT_PASSED")
        if sorted(r["version_id"] for r in manifest.get("parent_refs", [])) != wanted_parents:
            reasons.append("PARENT_MISMATCH")
        for key in COMPAT_KEYS:
            if key in req.get("compat", {}) and manifest.get("compat", {}).get(key) != req["compat"][key]:
                reasons.append(f"COMPAT_{key.upper()}")
        rights_reason = _rights_cover(s.scalar(select(StudioRights).where(StudioRights.asset_version_id == v.id)), req.get("intended_use"), req.get("territory"), today)
        if rights_reason:
            reasons.append(rights_reason)
        present = set(manifest.get("coverage", {}).get("present", []))
        covered = sorted(needed & present)
        missing = sorted(needed - present)
        v_panels = list(s.scalars(select(StudioPanel).where(StudioPanel.asset_version_id == v.id)))
        score, score_dims = _score_candidate(
            asset=asset, version=v, wo=wo, req=req, covered=covered, needed=needed, reasons=reasons, panels=v_panels,
        )
        evaluated.append({
            "asset_version_id": v.id, "asset_id": v.asset_id, "version_no": v.version_no,
            "reasons": reasons, "covered": covered, "missing": missing,
            "score": score, "dimensions": score_dims,
        })

    compatible = [e for e in evaluated if not e["reasons"]]
    if not evaluated:
        result, chosen = "REJECT_INCOMPATIBLE", None
    elif not compatible:
        result, chosen = "REJECT_INCOMPATIBLE", None
    else:
        best_coverage = max(len(e["covered"]) for e in compatible)
        top = [e for e in compatible if len(e["covered"]) == best_coverage]
        distinct_assets = {e["asset_id"] for e in top}
        if best_coverage == 0:
            result, chosen = "REJECT_INCOMPATIBLE", None
        elif len(distinct_assets) > 1 and not wo.asset_id and not req.get("auto_pick"):
            result, chosen = "ASK_USER", None
        else:
            chosen = max(top, key=lambda e: (e["score"], e["version_no"]))
            result = "REUSE_FULL" if not chosen["missing"] else "REUSE_PARTIAL"

    now = d.now_iso()
    chosen_panels: dict[str, str] = {}
    if chosen is not None:
        for pan in s.scalars(select(StudioPanel).where(StudioPanel.asset_version_id == chosen["asset_version_id"])):
            chosen_panels[pan.panel_code] = pan.id
        record_usage(s, p, chosen["asset_version_id"], "WORK_ORDER", wo.id, "REUSED_SOURCE")
        wo.chosen_version_id = chosen["asset_version_id"]
    for x in wo_panels:
        if chosen is not None and x.panel_code in chosen_panels:
            x.selected_panel_id, x.status = chosen_panels[x.panel_code], "REUSED"
        else:
            x.selected_panel_id, x.status = None, "MISSING"
        x.updated_at = now

    # 5.2 lifecycle transition: MATCH -> COMPATIBILITY_CHECK -> READY_FOR_APPROVAL; GAP -> REUSE_CHECK
    next_status = "READY_FOR_APPROVAL" if result == "REUSE_FULL" else "REUSE_CHECK"
    wo.reuse_result, wo.status, wo.updated_at = result, next_status, now
    wo.reuse_detail_json = d.canonical_json({
        "candidates": sorted(evaluated, key=lambda e: (-e["score"], -e["version_no"])),
        "chosen": chosen,
        "incompatibility_reason": "NO_CANDIDATE" if not evaluated else ("NO_COMPATIBLE_CANDIDATE" if not compatible else None),
    })
    audit(s, p, "work_order.reuse_check", "work_order", wo.id, {"result": result, "status": next_status})
    outbox(s, p, "work_order", wo.id, "work_order.reuse_checked", {"result": result, "status": next_status})
    s.flush()
    return work_order_dict(s, wo)


def confirm_reuse(s: Session, p: Principal, work_order_id: str, asset_version_id: str) -> dict[str, Any]:
    """User resolves ASK_USER by naming an evaluated, compatible candidate."""

    p.require("write")
    wo = get_scoped(s, StudioWorkOrder, p, work_order_id, "WORK_ORDER_NOT_FOUND")
    detail = _j(wo.reuse_detail_json or "{}")
    if wo.reuse_result != "ASK_USER" or not any(c["asset_version_id"] == asset_version_id and not c["reasons"] for c in detail.get("candidates", [])):
        raise StudioError("INVALID_REUSE_CONFIRMATION", "Version is not a compatible candidate awaiting confirmation.", 409)
    version = s.get(StudioAssetVersion, asset_version_id)
    req = _j(wo.requirements_json)
    req["auto_pick"] = True
    wo.requirements_json = d.canonical_json(req)
    wo.asset_id = version.asset_id
    return reuse_check(s, p, work_order_id)


def fulfill_work_order(s: Session, p: Principal, storage: ObjectStorage, work_order_id: str, upload_ids: dict[str, str],
                       compat: dict[str, Any] | None = None, rights: dict[str, Any] | None = None,
                       material_states: dict[str, str] | None = None) -> dict[str, Any]:
    """Create the missing panels from ingested uploads as a new version (patching a reused base if any)."""

    p.require("write")
    wo = get_scoped(s, StudioWorkOrder, p, work_order_id, "WORK_ORDER_NOT_FOUND")
    if wo.status not in ("REQUESTED", "REUSE_CHECK", "COMPATIBILITY_CHECK", "PROMPT_REVIEW", "GENERATION_QUEUED", "GENERATING", "INGESTING", "FAILED"):
        raise StudioError("WORK_ORDER_STATE", f"Cannot fulfill a work order in status {wo.status}.", 409)
    wo.status = "INGESTING"
    wo_panels = {x.panel_code: x for x in s.scalars(select(StudioWorkOrderPanel).where(StudioWorkOrderPanel.work_order_id == wo.id))}
    new_panels = []
    for code, upload_id in upload_ids.items():
        if code not in wo_panels:
            raise StudioError("UNKNOWN_PANEL", f"Panel {code} is not part of this work order.", 422)
        up = get_scoped(s, StudioUpload, p, upload_id, "UPLOAD_NOT_FOUND")
        if up.status != "INGESTED" or not up.content_hash:
            raise StudioError("UPLOAD_NOT_INGESTED", f"Upload for {code} is not ingested.", 409)
        info = _j(up.detail_json)
        new_panels.append({"panel_code": code, "storage_key": up.storage_key, "content_hash": up.content_hash, "info": info, "size": info["size"]})
    req = _j(wo.requirements_json)
    base = s.get(StudioAssetVersion, wo.chosen_version_id) if wo.chosen_version_id else None
    asset = s.get(StudioAsset, wo.asset_id) if wo.asset_id else None
    if asset is None:
        asset = create_asset(
            s, p, asset_type=wo.asset_type, name=req.get("name") or f"{wo.asset_type} {wo.id[:6]}",
            logical_key=req.get("logical_key"), campaign_id=wo.campaign_id,
            parent_asset_id=req.get("parent_asset_id"), attributes=req.get("attributes") or {},
            semantic_role=req.get("semantic_role"), brand=req.get("brand"), sku=req.get("sku"),
            scene_occupancy=req.get("scene_occupancy") or "UNSPECIFIED",
        )
        wo.asset_id = asset.id
    parents = req.get("parent_refs")
    version = create_version(s, p, storage, asset=asset, panels=new_panels, source_type="WORK_ORDER", source_ref=wo.id,
                             parent_refs=parents, rights=rights, compat={**(req.get("compat") or {}), **(compat or {})},
                             base_version=base, material_panels=material_states)
    now = d.now_iso()
    for code, x in wo_panels.items():
        if x.status != "REUSED" and code in upload_ids:
            row = s.scalar(select(StudioPanel).where(StudioPanel.asset_version_id == version["id"], StudioPanel.panel_code == code))
            x.selected_panel_id, x.status, x.updated_at = row.id, "GENERATED", now
    still_missing = [c for c, x in wo_panels.items() if x.required and x.status == "MISSING"]
    if version["status"] == "QUARANTINED":
        wo.status = "FAILED"
    else:
        wo.status = "READY_FOR_APPROVAL" if not still_missing else "REUSE_CHECK"
    wo.chosen_version_id, wo.updated_at = version["id"], now
    record_usage(s, p, version["id"], "WORK_ORDER", wo.id, "OUTPUT")
    audit(s, p, "work_order.fulfill", "work_order", wo.id, {"version": version["id"], "missing": still_missing, "status": wo.status})
    outbox(s, p, "work_order", wo.id, "work_order.fulfilled", {"version": version["id"], "missing": still_missing, "status": wo.status})
    s.flush()
    return {**work_order_dict(s, wo), "output_version": version, "still_missing": still_missing}


def add_material_state_version(
    s: Session,
    p: Principal,
    storage: ObjectStorage,
    asset_id: str,
    *,
    state_kind: str,
    upload_id: str,
    panel_code: str | None = None,
) -> dict[str, Any]:
    """Create a new immutable version attaching an independent Material State panel (EXTRUDED / SPREAD / THIN_LAYER)."""
    p.require("write")
    normalized_state = "THIN_LAYER" if state_kind == "EVEN_LAYER" else state_kind
    if normalized_state not in d.MATERIAL_STATES:
        raise StudioError("INVALID_MATERIAL_STATE", f"state_kind must be one of {d.MATERIAL_STATES}.", 422)
    asset = get_scoped(s, StudioAsset, p, asset_id, "ASSET_NOT_FOUND")
    if asset.asset_type != "PRODUCT_VISUAL":
        raise StudioError("MATERIAL_STATE_UNSUPPORTED", "Material states only apply to PRODUCT_VISUAL assets.", 422)
    up = get_scoped(s, StudioUpload, p, upload_id, "UPLOAD_NOT_FOUND")
    if up.status != "INGESTED" or not up.content_hash:
        raise StudioError("UPLOAD_NOT_INGESTED", "Upload must be ingested before attaching a material state.", 409)
    base = s.get(StudioAssetVersion, asset.current_version_id) if asset.current_version_id else None
    code = (panel_code or f"MATERIAL_{normalized_state}").strip().upper()
    info = _j(up.detail_json)
    new_panel = {"panel_code": code, "storage_key": up.storage_key, "content_hash": up.content_hash, "info": info, "size": info["size"]}

    existing_states: dict[str, str] = {}
    if base is not None:
        base_panels = {x.id: x.panel_code for x in s.scalars(select(StudioPanel).where(StudioPanel.asset_version_id == base.id))}
        for ms in s.scalars(select(StudioMaterialState).where(StudioMaterialState.asset_version_id == base.id)):
            if ms.panel_id in base_panels:
                existing_states[ms.state_kind] = base_panels[ms.panel_id]
    existing_states[normalized_state] = code

    version = create_version(
        s, p, storage, asset=asset, panels=[new_panel], source_type="MANUAL_UPLOAD",
        source_ref=upload_id, base_version=base, material_panels=existing_states,
    )
    audit(s, p, "asset.material_state", "asset_version", version["id"], {"state_kind": normalized_state, "panel_code": code})
    s.flush()
    return get_version(s, p, asset.id, version["id"])
