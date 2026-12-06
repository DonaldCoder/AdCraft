"""Independent Provider / Media worker: `python -m app.studio.generation.worker [--role provider|media|all]`.

Provider role: submit, reconcile, poll, cancel. Media role: collect (download, validate, quarantine, promote).
Neither role ever runs inside a database transaction while talking to a provider or to object storage."""

from __future__ import annotations

import argparse
import contextlib
import os
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.generation import adapters as ad
from app.studio.generation import service as svc
from app.studio.models import (
    StudioCapability,
    StudioCostLedger,
    StudioGenerationJob,
    StudioPanel,
    StudioPromptArtifact,
    StudioProviderTask,
    StudioSubmissionIntent,
)
from app.studio.storage import ObjectStorage

Sessions = Callable[[], contextlib.AbstractContextManager[Session]]


def _later(seconds: float) -> str:
    return svc.iso(svc.utcnow() + timedelta(seconds=seconds))


def _claim(s: Session, job_id: str, statuses: tuple[str, ...], worker_id: str) -> StudioGenerationJob | None:
    now = svc.iso(svc.utcnow())
    result = s.execute(update(StudioGenerationJob).where(
        StudioGenerationJob.id == job_id, StudioGenerationJob.status.in_(statuses),
        (StudioGenerationJob.lease_until.is_(None)) | (StudioGenerationJob.lease_until < now))
        .values(lease_owner=worker_id, lease_until=_later(svc.LEASE_S)))
    if result.rowcount != 1:
        return None
    s.expire_all()
    return s.get(StudioGenerationJob, job_id)


def _unlease(job: StudioGenerationJob) -> None:
    job.lease_owner, job.lease_until = None, None


def _validate_output(kind: str, data: bytes) -> dict[str, Any]:
    if not data:
        raise d.FileValidationError("EMPTY_OUTPUT", "Provider output is empty.")
    if kind == "VIDEO":
        if data[4:8] != b"ftyp":
            raise d.FileValidationError("NOT_MP4", "Provider output is not an MP4 container.")
        return {"mime": "video/mp4", "size": len(data)}
    info = d.sniff_image(data)
    if info["mime"] not in d.ALLOWED_UPLOAD_MIME:
        raise d.FileValidationError("UNSUPPORTED_FILE_TYPE", "Unsupported image type.")
    return {**info, "size": len(data)}


# --------------------------------------------------------------------------- recovery
def recover_expired(sessions: Sessions) -> int:
    """A worker that died between 'intent written' and 'outcome recorded' leaves the job SUBMITTING/RECONCILING.
    The provider may have accepted the request, so the job becomes SUBMIT_UNKNOWN (never a blind resubmit)."""

    now = svc.iso(svc.utcnow())
    count = 0
    with sessions() as s:
        for job in s.scalars(select(StudioGenerationJob).where(StudioGenerationJob.status.in_(("SUBMITTING", "RECONCILING")),
                                                              StudioGenerationJob.lease_until < now)):
            intent = s.scalars(select(StudioSubmissionIntent).where(StudioSubmissionIntent.job_id == job.id)
                               .order_by(StudioSubmissionIntent.attempt_no.desc())).first()
            if intent is not None and intent.status == "INTENDED":
                intent.status, intent.updated_at = "UNKNOWN", d.now_iso()
            _unlease(job)
            svc.set_status(s, job, "SUBMIT_UNKNOWN", next_action_at=now)
            count += 1
    return count


# --------------------------------------------------------------------------- provider role
def submit_one(sessions: Sessions, storage: ObjectStorage, job_id: str, environ: Mapping[str, str] | None, worker_id: str) -> str:
    with sessions() as s:
        job = _claim(s, job_id, ("BUDGET_RESERVED",), worker_id)
        if job is None:
            return "SKIPPED"
        cap = s.scalar(select(StudioCapability).where(StudioCapability.workspace_id == job.workspace_id, StudioCapability.code == job.capability_code))
        adapter = ad.get_adapter(cap.provider_id, environ)
        missing = adapter.missing_config()
        if missing:
            _unlease(job)
            job.error_code, job.next_action_at = "PROVIDER_NOT_CONFIGURED", _later(60)
            return "BLOCKED"
        refs = _load_references(s, storage, job)
        if isinstance(refs, str):
            _fail_before_submit(s, job, cap, refs)
            return "FAILED"
        prompt = s.get(StudioPromptArtifact, job.prompt_artifact_id)
        attempt_no = job.attempt_count + 1
        request_hash = d.hash_json({"prompt": job.prompt_hash, "params": job.params_hash, "key": job.client_request_key,
                                    "refs": [r["content_hash"] for r in refs], "model": cap.model_id})
        now = d.now_iso()
        s.add(StudioSubmissionIntent(id=d.new_id(), job_id=job.id, attempt_no=attempt_no, client_request_key=job.client_request_key,
                                     request_hash=request_hash, status="INTENDED", created_at=now, updated_at=now))
        job.attempt_count = attempt_no
        svc.set_status(s, job, "SUBMITTING")
        request = ad.SubmitRequest(capability={"code": cap.code, "model_id": cap.model_id, "model_version": cap.model_version}, prompt=prompt.body,
                                   params=svc._j(job.params_json), references=[{"role": r["role"], "mime": r["mime"], "data": r["data"]} for r in refs],
                                   client_request_key=job.client_request_key)
        provider_id = cap.provider_id
    # ---- the intent is committed; only now is the provider contacted (outside any transaction)
    try:
        result = adapter.submit(request)
    except Exception:  # noqa: BLE001 - any failure after sending is ambiguous by definition
        result = ad.SubmitResult("UNCERTAIN", error_code="SUBMIT_TIMEOUT")
    with sessions() as s:
        job = s.get(StudioGenerationJob, job_id)
        intent = s.scalar(select(StudioSubmissionIntent).where(StudioSubmissionIntent.job_id == job_id, StudioSubmissionIntent.attempt_no == attempt_no))
        _unlease(job)
        if result.outcome == "ACCEPTED":
            svc.attach_accepted(s, job, intent, provider_id, result.provider_job_id or "", via="SUBMIT", provider_request_id=result.provider_request_id, summary=result.raw)
        elif result.outcome == "REJECTED":
            now = d.now_iso()
            from app.studio.models import StudioProviderAttempt
            s.add(StudioProviderAttempt(id=d.new_id(), job_id=job.id, attempt_no=attempt_no, provider_id=provider_id, provider_request_id=result.provider_request_id,
                                        outcome="REJECTED", request_hash=request_hash, response_summary_json=d.canonical_json(result.raw),
                                        error_code=result.error_code, via="SUBMIT", submitted_at=now, created_at=now, updated_at=now))
            intent.status, intent.updated_at = "REJECTED", now
            svc._release(s, job)
            cap = s.scalar(select(StudioCapability).where(StudioCapability.workspace_id == job.workspace_id, StudioCapability.code == job.capability_code))
            svc.record_final(s, job, cap, status="FAILED", actual_fen=0, basis="REJECTED_AT_SUBMIT", error_code=result.error_code)
            svc.set_status(s, job, "FAILED", error_code=result.error_code, next_action_at=None)
        elif result.outcome == "NOT_SENT":
            intent.status, intent.updated_at = "NOT_ACCEPTED", d.now_iso()
            if job.attempt_count >= svc.MAX_NOT_SENT:
                svc._release(s, job)
                svc.set_status(s, job, "FAILED", error_code=result.error_code or "TRANSIENT_NETWORK", next_action_at=None)
            else:
                svc.set_status(s, job, "BUDGET_RESERVED", error_code=result.error_code, next_action_at=_later(min(2 ** job.attempt_count * 2, 300)))
        else:
            intent.status, intent.updated_at = "UNKNOWN", d.now_iso()
            svc.set_status(s, job, "SUBMIT_UNKNOWN", error_code=None, next_action_at=_later(1))
        return result.outcome


def _load_references(s: Session, storage: ObjectStorage, job: StudioGenerationJob) -> list[dict[str, Any]] | str:
    out = []
    for ref in svc._j(job.references_json) or []:
        if not ref.get("asset_version_id") or not ref.get("panel_code"):
            continue
        if not svc._rights_ok(s, ref["asset_version_id"]):
            return "RIGHTS_NOT_CLEARED"
        panel = s.scalar(select(StudioPanel).where(StudioPanel.asset_version_id == ref["asset_version_id"], StudioPanel.panel_code == ref["panel_code"]))
        if panel is None:
            return "REFERENCE_MISSING"
        data = storage.get(panel.storage_key)
        if d.sha256_bytes(data) != panel.content_hash or (ref.get("panel_hash") and ref["panel_hash"] != panel.content_hash):
            return "REFERENCE_HASH_MISMATCH"
        out.append({"role": ref["role"], "mime": panel.mime_type, "data": data, "content_hash": panel.content_hash})
    return out


def _fail_before_submit(s: Session, job: StudioGenerationJob, cap: StudioCapability, code: str) -> None:
    svc._release(s, job)
    svc.record_final(s, job, cap, status="FAILED", actual_fen=0, basis="BLOCKED_BEFORE_SUBMIT", error_code=code)
    _unlease(job)
    svc.set_status(s, job, "FAILED", error_code=code, next_action_at=None)


def reconcile_one(sessions: Sessions, job_id: str, environ: Mapping[str, str] | None, worker_id: str) -> str:
    with sessions() as s:
        job = _claim(s, job_id, ("SUBMIT_UNKNOWN",), worker_id)
        if job is None:
            return "SKIPPED"
        cap = s.scalar(select(StudioCapability).where(StudioCapability.workspace_id == job.workspace_id, StudioCapability.code == job.capability_code))
        key, provider_id = job.client_request_key, cap.provider_id
        svc.set_status(s, job, "RECONCILING")
    adapter = ad.get_adapter(provider_id, environ)
    try:
        result = adapter.lookup(key)
    except Exception:  # noqa: BLE001
        result = None
    with sessions() as s:
        job = s.get(StudioGenerationJob, job_id)
        intent = s.scalars(select(StudioSubmissionIntent).where(StudioSubmissionIntent.job_id == job_id).order_by(StudioSubmissionIntent.attempt_no.desc())).first()
        _unlease(job)
        if result is None:
            svc.set_status(s, job, "SUBMIT_UNKNOWN", next_action_at=_later(30))
            return "RETRY"
        if result.state == "FOUND":
            svc.attach_accepted(s, job, intent, provider_id, result.provider_job_id or "", via="RECONCILE")
            return "FOUND"
        if result.state == "UNSUPPORTED":
            svc.set_status(s, job, "MANUAL_RECONCILIATION", error_code="LOOKUP_UNSUPPORTED", next_action_at=None)
            return "MANUAL"
        job.reconcile_count += 1
        grace = svc.iso(svc.utcnow() - timedelta(seconds=svc.reconcile_grace_s(environ)))
        if job.reconcile_count >= svc.MIN_NOT_FOUND_LOOKUPS and intent.created_at <= grace:
            intent.status, intent.updated_at = "NOT_ACCEPTED", d.now_iso()
            job.reconcile_count = 0
            svc.set_status(s, job, "BUDGET_RESERVED", next_action_at=d.now_iso(), error_code=None)
            return "NOT_ACCEPTED"
        svc.set_status(s, job, "SUBMIT_UNKNOWN", next_action_at=_later(10))
        return "NOT_FOUND_YET"


def poll_one(sessions: Sessions, job_id: str, environ: Mapping[str, str] | None, worker_id: str) -> str:
    with sessions() as s:
        job = _claim(s, job_id, ("SUBMITTED", "RUNNING", "CANCEL_REQUESTED"), worker_id)
        if job is None:
            return "SKIPPED"
        task = s.scalar(select(StudioProviderTask).where(StudioProviderTask.job_id == job.id))
        provider_id, provider_job_id, cancelling = task.provider_id, task.provider_job_id, job.status == "CANCEL_REQUESTED"
    adapter = ad.get_adapter(provider_id, environ)
    status = None
    try:
        if cancelling:
            with contextlib.suppress(Exception):
                adapter.cancel(provider_job_id)
        status = adapter.query(provider_job_id)
    except Exception:  # noqa: BLE001
        status = None
    with sessions() as s:
        job = s.get(StudioGenerationJob, job_id)
        task = s.scalar(select(StudioProviderTask).where(StudioProviderTask.job_id == job_id))
        _unlease(job)
        task.poll_count, task.last_polled_at = task.poll_count + 1, d.now_iso()
        outcome = "ERROR"
        if status is not None:
            outcome = svc.apply_status(s, job, task, status.status, raw_status=status.raw_status, output_url=status.output_url,
                                       cost_fen=status.cost_fen, error_code=status.error_code)
        if job.status in ("SUBMITTED", "RUNNING", "CANCEL_REQUESTED"):
            job.next_action_at = _later(svc.POLL_INTERVAL_S if status is not None else 15)
        return outcome


# --------------------------------------------------------------------------- media role
def collect_one(sessions: Sessions, storage: ObjectStorage, job_id: str, environ: Mapping[str, str] | None, worker_id: str) -> str:
    with sessions() as s:
        job = _claim(s, job_id, ("COLLECTING",), worker_id)
        if job is None:
            return "SKIPPED"
        task = s.scalar(select(StudioProviderTask).where(StudioProviderTask.job_id == job.id))
        cap = s.scalar(select(StudioCapability).where(StudioCapability.workspace_id == job.workspace_id, StudioCapability.code == job.capability_code))
        url, provider_id, kind, ws = task.output_url, cap.provider_id, cap.kind, job.workspace_id
    adapter = ad.get_adapter(provider_id, environ)
    data, error = None, None
    try:
        if not url:
            raise ValueError("NO_OUTPUT_URL")
        data = adapter.download(url, svc.MAX_OUTPUT_BYTES[kind])
    except Exception as exc:  # noqa: BLE001
        error = str(exc)[:200] or type(exc).__name__
    if data is None:
        with sessions() as s:
            job = s.get(StudioGenerationJob, job_id)
            _unlease(job)
            job.collect_failures += 1
            job.error_code = "DOWNLOAD_FAILED"
            exhausted = job.collect_failures >= svc.MAX_COLLECT_FAILURES
            job.next_action_at = None if exhausted else _later(min(2 ** job.collect_failures, 300))
            d_audit = {"error": error, "failures": job.collect_failures, "exhausted": exhausted}
            from app.studio.core import audit
            audit(s, None, "generation.collect_failed", "generation_job", job.id, d_audit, workspace_id=job.workspace_id)
            return "STALLED" if exhausted else "RETRY"
    quarantine = f"workspaces/{ws}/generation-quarantine/{job_id}/{uuid.uuid4().hex}"
    storage.put(quarantine, data)
    digest = d.sha256_bytes(data)
    try:
        info = _validate_output(kind, data)
        key = f"workspaces/{ws}/generation/{job_id}/{digest[7:]}.{'mp4' if kind == 'VIDEO' else {'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp'}[info['mime']]}"
        storage.put(key, data)
        storage.delete(quarantine)
        invalid = None
    except d.FileValidationError as exc:
        key, info, invalid = None, {"message": str(exc), "quarantine_key": quarantine}, exc.code
    with sessions() as s:
        job = s.get(StudioGenerationJob, job_id)
        cap = s.scalar(select(StudioCapability).where(StudioCapability.workspace_id == job.workspace_id, StudioCapability.code == job.capability_code))
        _unlease(job)
        ledger = s.scalar(select(StudioCostLedger).where(StudioCostLedger.job_id == job.id, StudioCostLedger.entry_type == "SETTLEMENT"))
        actual, basis = (ledger.amount_fen, ledger.note) if ledger else (0, "UNREPORTED_NO_CHARGE_ASSUMED")
        if invalid is None:
            svc.record_final(s, job, cap, status="SUCCEEDED", actual_fen=actual, basis=basis, output_key=key, output_hash=digest, output_info=info)
            svc.set_status(s, job, "SUCCEEDED", error_code=None, next_action_at=None)
            svc.outbox(s, None, "generation_job", job.id, "generation.succeeded", {"output_hash": digest}, workspace_id=job.workspace_id)
            return "SUCCEEDED"
        svc.record_final(s, job, cap, status="RESULT_INVALID", actual_fen=actual, basis=basis, error_code=invalid, output_hash=digest, output_info=info)
        svc.set_status(s, job, "RESULT_INVALID", error_code=invalid, next_action_at=None)
        return "RESULT_INVALID"


# --------------------------------------------------------------------------- loop
def _due(sessions: Sessions, statuses: tuple[str, ...], limit: int = 25) -> list[str]:
    now = svc.iso(svc.utcnow())
    with sessions() as s:
        return list(s.scalars(select(StudioGenerationJob.id).where(
            StudioGenerationJob.status.in_(statuses), StudioGenerationJob.next_action_at.is_not(None), StudioGenerationJob.next_action_at <= now)
            .order_by(StudioGenerationJob.next_action_at).limit(limit)))


def run_once(sessions: Sessions, storage: ObjectStorage, environ: Mapping[str, str] | None = None, *, role: str = "all", worker_id: str | None = None) -> dict[str, int]:
    worker_id = worker_id or f"{role}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    counts: dict[str, int] = {}

    def bump(name: str) -> None:
        counts[name] = counts.get(name, 0) + 1

    if role in ("provider", "all"):
        counts["recovered"] = recover_expired(sessions)
        for job_id in _due(sessions, ("BUDGET_RESERVED",)):
            bump("submit:" + submit_one(sessions, storage, job_id, environ, worker_id))
        for job_id in _due(sessions, ("SUBMIT_UNKNOWN",)):
            bump("reconcile:" + reconcile_one(sessions, job_id, environ, worker_id))
        for job_id in _due(sessions, ("SUBMITTED", "RUNNING", "CANCEL_REQUESTED")):
            bump("poll:" + poll_one(sessions, job_id, environ, worker_id))
    if role in ("media", "all"):
        for job_id in _due(sessions, ("COLLECTING",)):
            bump("collect:" + collect_one(sessions, storage, job_id, environ, worker_id))
    return counts


def main() -> None:
    from app.core.config import get_settings
    from app.services.persistence_bootstrap import PersistenceBootstrapService
    from app.studio.agents.service import make_sessions
    from app.studio.storage import storage_from_environment

    parser = argparse.ArgumentParser()
    parser.add_argument("--role", choices=("provider", "media", "all"), default="all")
    parser.add_argument("--interval", type=float, default=2.0)
    args = parser.parse_args()
    settings = get_settings()
    PersistenceBootstrapService(settings).bootstrap()
    sessions, storage = make_sessions(settings), storage_from_environment(settings.media_data_dir / "studio")
    while True:
        counts = run_once(sessions, storage, role=args.role)
        if any(v for k, v in counts.items() if k != "recovered") or counts.get("recovered"):
            print(counts, flush=True)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
