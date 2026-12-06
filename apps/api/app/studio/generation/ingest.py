"""Turn finished panel generations into a new asset version through the normal work-order path (no second ingestion route)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.studio import assets
from app.studio import domain as d
from app.studio.core import Principal, audit, get_scoped
from app.studio.errors import StudioError
from app.studio.models import (
    StudioGenerationJob,
    StudioGenerationRecord,
    StudioPanel,
    StudioUpload,
    StudioWorkOrder,
    StudioWorkOrderPanel,
)
from app.studio.storage import ObjectStorage


def ingest_generated_panels(s: Session, p: Principal, storage: ObjectStorage, work_order_id: str, *,
                            rights: dict[str, Any] | None = None, material_states: dict[str, str] | None = None) -> dict[str, Any]:
    p.require("write")
    wo = get_scoped(s, StudioWorkOrder, p, work_order_id, "WORK_ORDER_NOT_FOUND")
    missing = {x.panel_code for x in s.scalars(select(StudioWorkOrderPanel).where(StudioWorkOrderPanel.work_order_id == wo.id)) if x.status == "MISSING"}
    jobs = {}
    for job in s.scalars(select(StudioGenerationJob).where(StudioGenerationJob.work_order_id == wo.id, StudioGenerationJob.status == "SUCCEEDED")
                         .order_by(StudioGenerationJob.created_at)):
        if job.panel_code in missing:
            jobs[job.panel_code] = job
    if not jobs:
        raise StudioError("NOTHING_TO_INGEST", "No finished generation is waiting for a missing panel.", 409)
    now = d.now_iso()
    upload_ids: dict[str, str] = {}
    records: dict[str, str] = {}
    for code, job in jobs.items():
        record = s.scalar(select(StudioGenerationRecord).where(StudioGenerationRecord.job_id == job.id))
        data = storage.get(record.output_storage_key)
        if d.sha256_bytes(data) != record.output_hash:
            raise StudioError("OUTPUT_HASH_MISMATCH", "Stored generation output no longer matches its recorded hash.", 500, panel_code=code)
        info = d.validate_image_upload(data, d.sniff_image(data)["mime"])
        upload_id = d.new_id()
        s.add(StudioUpload(id=upload_id, workspace_id=p.workspace_id, campaign_id=wo.campaign_id, filename=f"{code}.generated", declared_mime=info["mime"],
                           declared_size=len(data), purpose=d.canonical_json({"source": "GENERATION", "job_id": job.id}), status="INGESTED",
                           storage_key=record.output_storage_key, content_hash=record.output_hash, detail_json=d.canonical_json({**info, "size": len(data)}),
                           created_by=p.user_id, expires_at=now, created_at=now, updated_at=now))
        upload_ids[code], records[code] = upload_id, record.id
    s.flush()
    result = assets.fulfill_work_order(s, p, storage, wo.id, upload_ids, rights=rights, material_states=material_states)
    for code, record_id in records.items():
        panel = s.scalar(select(StudioPanel).where(StudioPanel.asset_version_id == result["output_version"]["id"], StudioPanel.panel_code == code))
        if panel is not None:
            panel.generation_record_id = record_id
    audit(s, p, "generation.ingest", "work_order", wo.id, {"panels": sorted(upload_ids)})
    return {**result, "ingested_panels": sorted(upload_ids)}
