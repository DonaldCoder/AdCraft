"""QA runs (deterministic checks + validated A9 judgement), targeted rework (max two automatic rounds) and candidate selection."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.agents import runtime as agent_runtime
from app.studio.core import Principal, audit, get_scoped, outbox
from app.studio.errors import StudioError
from app.studio.generation import service as gen
from app.studio.media import ffmpeg, labels, vision
from app.studio.models import (
    StudioAgentTask,
    StudioApprovalRequest,
    StudioArtifact,
    StudioBudgetReservation,
    StudioCampaign,
    StudioCompiledPrompt,
    StudioGenerationJob,
    StudioGenerationRecord,
    StudioPanel,
    StudioPromptArtifact,
    StudioQaAnnotation,
    StudioQaRun,
    StudioReferenceBundle,
    StudioRework,
    StudioShot,
    StudioShotPackage,
)
from app.studio.qa import checks as chk
from app.studio.qa.dimensions import (
    ALL_CHECKS,
    DIMENSIONS,
    QA_SCORES,
    SEVERITIES,
    SEVERITY_RANK,
    required_checks,
)
from app.studio.storage import ObjectStorage

MAX_AUTO_ROUNDS = 2
SPEC_SECTIONS = ("label", "packaging", "face", "clothing", "anchor")


def _j(text: str | None) -> Any:
    return json.loads(text) if text else None


def run_dict(row: StudioQaRun, *, detail: bool = True) -> dict[str, Any]:
    out = {"id": row.id, "campaign_id": row.campaign_id, "shot_id": row.shot_id, "generation_record_id": row.generation_record_id, "round_no": row.round_no,
           "parent_qa_run_id": row.parent_qa_run_id, "derived_from": _j(row.derived_from_json), "media_hash": row.media_hash, "spec_hash": row.spec_hash,
           "status": row.status, "verdict": row.verdict, "a9_task_id": row.a9_task_id, "created_at": row.created_at, "completed_at": row.completed_at,
           "check_summary": {c["code"]: c["status"] for c in _j(row.checks_json)}}
    if detail:
        out.update(checks=_j(row.checks_json), frames=_j(row.frames_json), dimensions=_j(row.dimensions_json), findings=_j(row.findings_json),
                   scores=_j(row.scores_json), rework_plan=_j(row.rework_plan_json), spec=_j(row.spec_json))
    return out


# --------------------------------------------------------------------------- context resolution
def _context(s: Session, job: StudioGenerationJob) -> dict[str, Any]:
    prompt = s.get(StudioPromptArtifact, job.prompt_artifact_id)
    compiled = s.scalar(select(StudioCompiledPrompt).where(StudioCompiledPrompt.prompt_artifact_id == job.prompt_artifact_id))
    if compiled is None:
        raise StudioError("COMPILED_PROMPT_MISSING", "The job's prompt was not produced by the compiler.", 409)
    pkg = s.get(StudioShotPackage, compiled.shot_package_id)
    bundle = s.scalar(select(StudioReferenceBundle).where(StudioReferenceBundle.shot_package_id == pkg.id))
    return {"prompt": prompt, "compiled": compiled, "package": pkg, "bundle": bundle, "refs": _j(bundle.refs_json) if bundle else []}


def _panel_for(s: Session, ref: dict[str, Any]) -> StudioPanel | None:
    pinned = ref.get("panel_hash") or ref.get("content_hash")
    return s.scalar(select(StudioPanel).where(StudioPanel.asset_version_id == ref["asset_version_id"], StudioPanel.panel_code == ref["panel_code"],
                                              StudioPanel.content_hash == pinned))


def provenance_check(s: Session, storage: ObjectStorage, job: StudioGenerationJob, record: StudioGenerationRecord, ctx: dict[str, Any],
                     media_hash: str, derived: dict[str, Any] | None) -> dict[str, Any]:
    problems: list[str] = []
    prompt, compiled, bundle = ctx["prompt"], ctx["compiled"], ctx["bundle"]
    g3 = s.scalars(select(StudioApprovalRequest).where(
        StudioApprovalRequest.workspace_id == job.workspace_id, StudioApprovalRequest.gate_code == "G3",
        StudioApprovalRequest.artifact_version_id == prompt.id, StudioApprovalRequest.status == "APPROVED")).first()
    if g3 is None or g3.content_hash != prompt.prompt_hash:
        problems.append("G3_NOT_APPROVED_FOR_EXACT_PROMPT")
    if not (job.prompt_hash == prompt.prompt_hash == record.prompt_hash):
        problems.append("PROMPT_HASH_MISMATCH")
    if bundle is None or bundle.bundle_hash != compiled.bundle_hash:
        problems.append("BUNDLE_HASH_MISMATCH")
    pinned = sorted((r["asset_version_id"], r["panel_code"], r.get("panel_hash") or r.get("content_hash")) for r in ctx["refs"])
    used = sorted((r["asset_version_id"], r["panel_code"], r.get("panel_hash")) for r in _j(job.references_json))
    if pinned != used:
        problems.append("REFERENCES_NOT_EXACT_BUNDLE")
    if _j(record.references_json) != _j(job.references_json):
        problems.append("RECORD_REFERENCES_MISMATCH")
    for ref in ctx["refs"]:
        if not gen._rights_ok(s, ref["asset_version_id"]):
            problems.append(f"RIGHTS_NOT_CLEARED:{ref['asset_version_id']}")
        panel = _panel_for(s, ref)
        if panel is None:
            problems.append(f"PINNED_PANEL_MISSING:{ref['panel_code']}")
    if derived is None:
        if record.output_hash != media_hash:
            problems.append("OUTPUT_HASH_MISMATCH")
    elif derived.get("source_hash") != record.output_hash:
        problems.append("DERIVED_SOURCE_MISMATCH")
    return {"code": "PROVENANCE", "status": "FAIL" if problems else "PASS", "dimension": ALL_CHECKS["PROVENANCE"]["dimension"],
            "severity": "BLOCK" if problems else "INFO", "repair": None, "problems": problems, "evidence_frame_ids": [],
            "measured": {"prompt_hash": prompt.prompt_hash, "bundle_hash": compiled.bundle_hash, "output_hash": media_hash, "record_id": record.id}}


# --------------------------------------------------------------------------- run creation
def _select_job(s: Session, p: Principal, shot: StudioShot, job_id: str | None) -> tuple[StudioGenerationJob, StudioGenerationRecord]:
    if job_id:
        job = get_scoped(s, StudioGenerationJob, p, job_id, "JOB_NOT_FOUND")
        if job.shot_id != shot.id:
            raise StudioError("JOB_SHOT_MISMATCH", "The job belongs to another shot.", 409)
    else:
        job = s.scalars(select(StudioGenerationJob).where(
            StudioGenerationJob.workspace_id == p.workspace_id, StudioGenerationJob.shot_id == shot.id, StudioGenerationJob.status == "SUCCEEDED")
            .order_by(StudioGenerationJob.created_at.desc())).first()
        if job is None:
            raise StudioError("NO_GENERATED_CLIP", "This shot has no successfully generated clip.", 409)
    record = s.scalar(select(StudioGenerationRecord).where(StudioGenerationRecord.job_id == job.id))
    if record is None or record.status != "SUCCEEDED" or not record.output_storage_key:
        raise StudioError("NO_GENERATED_CLIP", "The job has no collected output.", 409, job_status=job.status)
    return job, record


def _validate_spec(spec: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(spec, dict):
        raise StudioError("INVALID_QA_SPEC", "spec must be an object.", 422)
    unknown = set(spec) - set(SPEC_SECTIONS) - {"frame_times_ms"}
    if unknown:
        raise StudioError("INVALID_QA_SPEC", f"Unknown spec sections: {sorted(unknown)}.", 422)
    return spec


def start_run(s: Session, p: Principal, storage: ObjectStorage, shot_id: str, *, spec: dict[str, Any], job_id: str | None = None,
              round_no: int = 0, parent_qa_run_id: str | None = None, media: tuple[str, str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Run the deterministic checks on one exact clip and open the A9 task. `media` = (storage key, hash, derived_from) for composited derivatives."""

    p.require("write")
    shot = get_scoped(s, StudioShot, p, shot_id, "SHOT_NOT_FOUND")
    spec = _validate_spec(spec)
    job, record = _select_job(s, p, shot, job_id)
    key, media_hash, derived = (record.output_storage_key, record.output_hash, None) if media is None else media
    spec_hash = d.hash_json(spec)
    existing = s.scalar(select(StudioQaRun).where(StudioQaRun.workspace_id == p.workspace_id, StudioQaRun.generation_record_id == record.id,
                                                  StudioQaRun.media_hash == media_hash, StudioQaRun.spec_hash == spec_hash, StudioQaRun.round_no == round_no))
    if existing is not None:
        return run_dict(existing)
    ctx = _context(s, job)
    needed = required_checks(_j(ctx["package"].content_json), ctx["refs"])
    clip = storage.get(key)
    actual_hash = d.sha256_bytes(clip)
    prov = provenance_check(s, storage, job, record, ctx, media_hash, derived)
    if actual_hash != media_hash:
        prov["status"], prov["severity"] = "FAIL", "BLOCK"
        prov["problems"].append("STORED_BYTES_HASH_MISMATCH")

    def reference(role: str) -> Image.Image:
        ref = next((r for r in ctx["refs"] if r.get("role") == role), None)
        panel = _panel_for(s, ref) if ref else None
        if panel is None:
            raise StudioError("REFERENCE_UNAVAILABLE", f"No pinned '{role}' reference panel for this shot.", 409)
        data = storage.get(panel.storage_key)
        if d.sha256_bytes(data) != panel.content_hash:
            raise StudioError("PANEL_HASH_MISMATCH", "Stored reference bytes no longer match their hash.", 409)
        return vision.load(data)

    run_id = d.new_id()
    with ffmpeg.tempdir() as tmp:
        path = Path(tmp) / "clip.mp4"
        path.write_bytes(clip)
        shot_dict = {"duration_ms": shot.duration_ms, "aspect": shot.aspect}
        results, frame_list, extra = chk.run_media_checks(path, shot_dict, spec, needed, reference, engine=labels.get_ocr_engine())
        frames_obj: chk.Frames = extra["frames"]
        for frame in frame_list:
            png = frames_obj.png(frame["t_ms"])
            frame["storage_key"] = f"studio/qa/{run_id}/{frame['frame_id']}.png"
            frame["hash"] = d.sha256_bytes(png)
            storage.put(frame["storage_key"], png)
    results.append(prov)
    now = d.now_iso()
    row = StudioQaRun(id=run_id, workspace_id=p.workspace_id, campaign_id=shot.campaign_id, shot_id=shot.id, generation_record_id=record.id, round_no=round_no,
                      parent_qa_run_id=parent_qa_run_id, derived_from_json=d.canonical_json(derived) if derived else None, media_key=key, media_hash=media_hash,
                      spec_json=d.canonical_json(spec), spec_hash=spec_hash, checks_json=d.canonical_json(results), frames_json=d.canonical_json(frame_list),
                      status="AWAITING_AGENT", verdict="PENDING", created_by=p.user_id, created_at=now, updated_at=now)
    s.add(row)
    s.flush()
    evidence = {"qa_run_id": row.id, "shot_code": shot.shot_code, "duration_ms": shot.duration_ms, "dimensions": list(DIMENSIONS), "score_keys": list(QA_SCORES),
                "frames": [{"frame_id": f["frame_id"], "t_ms": f["t_ms"], "hash": f["hash"]} for f in frame_list],
                "deterministic_checks": [{"code": c["code"], "status": c["status"], "problems": c.get("problems", []), "evidence_frame_ids": c.get("evidence_frame_ids", [])} for c in results],
                "rules": "Report only what the evidence frames or timeline show; every HARD_FAIL finding must cite evidence_frame_ids. You cannot approve, lock or override a deterministic FAIL."}
    task = agent_runtime.create_task(s, p, campaign_id=shot.campaign_id, agent_id="A9", task_type="QA", params={"qa_run_id": row.id, "evidence": evidence},
                                     idempotency_key=f"{shot.campaign_id}:qa:{row.id}", stage="QA")
    row.a9_task_id = task["id"]
    audit(s, p, "qa.start", "qa_run", row.id, {"shot": shot.shot_code, "round": round_no, "media_hash": media_hash})
    s.flush()
    return run_dict(row)


# --------------------------------------------------------------------------- judging
def _validate_item(item: Any, frame_ids: set[str], duration_ms: int) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(item, dict):
        return None, "NOT_AN_OBJECT"
    dim, sev = item.get("dimension"), item.get("severity", "INFO")
    if dim not in DIMENSIONS:
        return None, "UNKNOWN_DIMENSION"
    if sev not in SEVERITIES:
        return None, "UNKNOWN_SEVERITY"
    cited = [f for f in item.get("evidence_frame_ids", []) if isinstance(f, str)]
    if any(f not in frame_ids for f in cited):
        return None, "UNKNOWN_EVIDENCE_FRAME"
    start, end = item.get("t_start_ms"), item.get("t_end_ms")
    has_range = isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= duration_ms
    if sev in ("BLOCK", "HARD_FAIL") and not (cited or has_range):
        return None, "HARD_FAIL_WITHOUT_EVIDENCE"
    clean = {"code": str(item.get("code") or f"A9_{dim}"), "dimension": dim, "severity": "HARD_FAIL" if sev == "BLOCK" else sev, "source": "A9",
             "evidence_frame_ids": cited, "note": str(item.get("note", ""))[:500]}
    if has_range:
        clean.update(t_start_ms=start, t_end_ms=end)
    if isinstance(item.get("score"), int) and 0 <= item["score"] <= 5:
        clean["score"] = item["score"]
    return clean, None


def judge(checks: list[dict[str, Any]], frames: list[dict[str, Any]], duration_ms: int, a9: dict[str, Any] | None, shot_code: str) -> dict[str, Any]:
    """Pure: combine deterministic results with the evidence-validated part of the A9 reports."""

    frame_ids = {f["frame_id"] for f in frames}
    findings: list[dict[str, Any]] = []
    for c in checks:
        if c["status"] == "FAIL":
            findings.append({"code": c["code"], "dimension": c["dimension"], "severity": c["severity"], "source": "DETERMINISTIC", "problems": c.get("problems", []),
                             "evidence_frame_ids": c.get("evidence_frame_ids", []), "repair": c.get("repair")})
    rejected: list[dict[str, Any]] = []
    scores: dict[str, int] = {}
    dim_reports: list[dict[str, Any]] = []
    a9_fail = False
    if a9:
        qa, cont = a9.get("QAReport") or {}, a9.get("ContinuityReport") or {}
        a9_fail = qa.get("verdict") == "FAIL"
        for item in qa.get("findings", []):
            clean, why = _validate_item(item, frame_ids, duration_ms)
            if clean is None:
                rejected.append({"item": item, "reason": why})
            elif clean["severity"] != "INFO" or clean.get("note"):
                findings.append({**clean, "repair": "REGENERATE"})
        for item in cont.get("dimensions", []):
            clean, why = _validate_item(item, frame_ids, duration_ms)
            if clean is None:
                rejected.append({"item": item, "reason": why})
            else:
                dim_reports.append(clean)
                if clean["severity"] in ("HARD_FAIL", "WARN") and not any(f["dimension"] == clean["dimension"] and f["source"] == "A9" for f in findings):
                    findings.append({**clean, "repair": "REGENERATE"})
        for key, value in (qa.get("scores") or {}).items():
            if key in QA_SCORES and isinstance(value, int) and 0 <= value <= 5:
                scores[key] = value
    dimensions = []
    for dim in DIMENSIONS:
        sources, worst, score = [], "INFO", None
        for c in checks:
            if c["dimension"] == dim and c["status"] in ("PASS", "FAIL"):
                sources.append(c["code"])
                score = 5 if c["status"] == "PASS" and score is None else (0 if c["status"] == "FAIL" else score)
                if c["status"] == "FAIL" and SEVERITY_RANK[c["severity"]] < SEVERITY_RANK[worst]:
                    worst = c["severity"]
        for r in dim_reports:
            if r["dimension"] == dim:
                sources.append("A9")
                score = r["score"] if score is None and "score" in r else score
                if SEVERITY_RANK[r["severity"]] < SEVERITY_RANK[worst]:
                    worst = r["severity"]
        dimensions.append({"dimension": dim, "assessed": bool(sources), "sources": sources, "severity": worst if sources else None, "score": score})
    blocked = [f for f in findings if f["severity"] == "BLOCK"]
    hard = [f for f in findings if f["severity"] == "HARD_FAIL"]
    unready = [c for c in checks if c["status"] in ("NOT_RUN", "ERROR")]
    if blocked:
        verdict = "BLOCKED"
    elif hard:
        verdict = "FAILED"
    elif unready:
        verdict = "NEEDS_INPUT"
    elif a9 is None or (a9_fail and not hard):
        verdict = "NEEDS_INPUT"
        if a9_fail:
            findings.append({"code": "A9_FAIL_WITHOUT_EVIDENCE", "dimension": "TIMELINE", "severity": "WARN", "source": "SERVER",
                             "note": "A9 reported FAIL but no finding survived evidence validation; a person must review."})
    else:
        verdict = "PASSED"
    plan: dict[str, Any] = {"targets": [], "advisory_from_a9": (a9 or {}).get("ReworkPlan")}
    if verdict == "FAILED":
        repairs = {f.get("repair") or "REGENERATE" for f in hard}
        action = "COMPOSITE_L0" if repairs == {"COMPOSITE_L0"} else "REGENERATE"
        plan["targets"] = [{"shot_code": shot_code, "action": action, "defect_codes": sorted({f["code"] for f in hard}),
                            "evidence_frame_ids": sorted({e for f in hard for e in f.get("evidence_frame_ids", [])})}]
    return {"verdict": verdict, "findings": findings, "rejected": rejected, "dimensions": dimensions, "scores": scores, "plan": plan}


def complete_run(s: Session, qa_run_id: str, p: Principal | None = None) -> dict[str, Any]:
    row = s.get(StudioQaRun, qa_run_id)
    if row is None or (p is not None and row.workspace_id != p.workspace_id):
        raise StudioError("QA_RUN_NOT_FOUND", "Not found.", 404)
    if row.status == "COMPLETE":
        return run_dict(row)
    task = s.get(StudioAgentTask, row.a9_task_id)
    if task is None or task.status != "SUCCEEDED":
        raise StudioError("A9_NOT_FINISHED", "The A9 task has not succeeded yet.", 409, task_status=task.status if task else None)
    arts: dict[str, Any] = {}
    ids = []
    for out in _j(task.output_refs_json):
        art = s.get(StudioArtifact, out["artifact_id"])
        if art is not None and art.content_hash == out["content_hash"]:
            arts[art.artifact_type] = _j(art.content_json)
            ids.append(art.id)
    shot = s.get(StudioShot, row.shot_id)
    result = judge(_j(row.checks_json), _j(row.frames_json), shot.duration_ms, arts, shot.shot_code)
    row.verdict, row.status, row.completed_at, row.updated_at = result["verdict"], "COMPLETE", d.now_iso(), d.now_iso()
    row.dimensions_json, row.scores_json = d.canonical_json(result["dimensions"]), d.canonical_json(result["scores"])
    row.findings_json = d.canonical_json(result["findings"] + [{"code": "A9_ITEM_REJECTED", "severity": "INFO", "source": "SERVER", **r} for r in result["rejected"]])
    row.rework_plan_json, row.a9_artifact_ids_json = d.canonical_json(result["plan"]), d.canonical_json(ids)
    principal = p or _system(s, row.workspace_id)
    audit(s, principal, "qa.complete", "qa_run", row.id, {"verdict": row.verdict})
    outbox(s, principal, "qa_run", row.id, "qa.failed" if row.verdict in ("FAILED", "BLOCKED") else "qa.completed", {"verdict": row.verdict, "shot_id": row.shot_id})
    s.flush()
    return run_dict(row)


def _system(s: Session, workspace_id: str) -> Principal:
    from app.studio.identity import service_principal
    return service_principal(s, workspace_id)


def get_run(s: Session, p: Principal, qa_run_id: str) -> dict[str, Any]:
    p.require("read")
    return run_dict(get_scoped(s, StudioQaRun, p, qa_run_id, "QA_RUN_NOT_FOUND"))


def frame_bytes(s: Session, p: Principal, storage: ObjectStorage, qa_run_id: str, frame_id: str) -> bytes:
    p.require("read")
    row = get_scoped(s, StudioQaRun, p, qa_run_id, "QA_RUN_NOT_FOUND")
    frame = next((f for f in _j(row.frames_json) if f["frame_id"] == frame_id), None)
    if frame is None:
        raise StudioError("FRAME_NOT_FOUND", "Not found.", 404)
    return storage.get(frame["storage_key"])


# --------------------------------------------------------------------------- rework
def _auto_rounds(s: Session, shot_id: str) -> int:
    return s.scalar(select(func.count()).select_from(StudioRework).where(
        StudioRework.shot_id == shot_id, StudioRework.kind.in_(("REGENERATE", "COMPOSITE_L0")), StudioRework.auto == 1)) or 0


def rework_dict(row: StudioRework) -> dict[str, Any]:
    return {"id": row.id, "shot_id": row.shot_id, "qa_run_id": row.qa_run_id, "round_no": row.round_no, "kind": row.kind, "auto": bool(row.auto), "status": row.status,
            "parent_task_id": row.parent_task_id, "revision_reason": row.revision_reason, "affected": _j(row.affected_json), "job_id": row.job_id,
            "reservation_id": row.reservation_id, "result_qa_run_id": row.result_qa_run_id, "decision": row.decision, "decision_reason": row.decision_reason}


def _l0_panel(s: Session, ctx: dict[str, Any]) -> StudioPanel:
    ref = next((r for r in ctx["refs"] if r.get("role") == "label"), None)
    panel = _panel_for(s, ref) if ref else None
    if panel is None:
        raise StudioError("L0_UNAVAILABLE", "The pinned LABEL-L0 panel is not available.", 409)
    return panel


def composite_clip(storage: ObjectStorage, clip_key: str, l0_png: bytes, spec: dict[str, Any], out_key: str) -> tuple[str, str]:
    """Deterministically overlay the L0 artwork on the label region for the whole clip. Returns (key, sha256 hash)."""

    label = spec.get("label") or {}
    roi = vision.parse_roi(label.get("roi"), "label.roi")
    quad = [tuple(x) for x in label["quad"]] if label.get("quad") else labels.quad_from_roi(roi)
    with ffmpeg.tempdir() as tmp:
        src, overlay, dst = Path(tmp) / "in.mp4", Path(tmp) / "label.png", Path(tmp) / "out.mp4"
        src.write_bytes(storage.get(clip_key))
        summary = ffmpeg.summarize(ffmpeg.probe(src))
        canvas = (summary["width"], summary["height"])
        overlay.write_bytes(vision.to_png(labels.warp_label(vision.load(l0_png), quad, canvas)))
        done = ffmpeg.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-i", str(overlay), "-filter_complex", "[0:v][1:v]overlay=0:0:format=auto,format=yuv420p[v]",
                           "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-movflags", "+faststart", str(dst)])
        if done.returncode != 0:
            raise StudioError("COMPOSITE_FAILED", "ffmpeg could not composite the label.", 502, stderr=done.stderr.decode(errors="replace")[-300:])
        data = dst.read_bytes()
    storage.put(out_key, data)
    return out_key, d.sha256_bytes(data)


def trigger_rework(s: Session, p: Principal, storage: ObjectStorage, qa_run_id: str, *, escalation_id: str | None = None,
                   environ: dict[str, str] | None = None) -> dict[str, Any]:
    """One targeted rework for the failing shot only. Automatic rounds stop at two; then a person decides."""

    p.require("write")
    run = get_scoped(s, StudioQaRun, p, qa_run_id, "QA_RUN_NOT_FOUND")
    if run.verdict != "FAILED":
        raise StudioError("REWORK_NOT_APPLICABLE", f"Only a FAILED QA run can be reworked (this one is {run.verdict}).", 409)
    found = select(StudioRework).where(StudioRework.qa_run_id == run.id)
    if escalation_id is not None:
        found = found.where(StudioRework.kind != "ESCALATION")
    existing = s.scalars(found.order_by(StudioRework.created_at)).first()
    if existing is not None:
        return rework_dict(existing)
    shot = s.get(StudioShot, run.shot_id)
    plan = _j(run.rework_plan_json)["targets"][0]
    used = _auto_rounds(s, shot.id)
    manual = escalation_id is not None
    if used >= MAX_AUTO_ROUNDS and not manual:
        row = StudioRework(id=d.new_id(), workspace_id=p.workspace_id, campaign_id=run.campaign_id, shot_id=shot.id, qa_run_id=run.id, round_no=used + 1,
                           kind="ESCALATION", auto=1, status="OPEN", parent_task_id=run.a9_task_id, revision_reason="Two automatic rework rounds were used; a person must decide.",
                           affected_json=d.canonical_json({"shot_code": shot.shot_code, "defect_codes": plan["defect_codes"]}), created_by=p.user_id,
                           created_at=d.now_iso(), updated_at=d.now_iso())
        s.add(row)
        audit(s, p, "rework.escalate", "rework", row.id, {"shot": shot.shot_code, "rounds_used": used})
        s.flush()
        return rework_dict(row)
    round_no = used + 1
    reason = f"QA round {run.round_no} failed: {', '.join(plan['defect_codes'])}"
    affected = {"shot_id": shot.id, "shot_code": shot.shot_code, "defect_codes": plan["defect_codes"], "evidence_frame_ids": plan["evidence_frame_ids"],
                "generation_record_id": run.generation_record_id}
    base = dict(id=d.new_id(), workspace_id=p.workspace_id, campaign_id=run.campaign_id, shot_id=shot.id, qa_run_id=run.id, round_no=round_no,
                auto=0 if manual else 1, parent_task_id=run.a9_task_id, revision_reason=reason, created_by=p.user_id, created_at=d.now_iso(), updated_at=d.now_iso())
    spec = _j(run.spec_json)
    job = s.scalar(select(StudioGenerationJob).join(StudioGenerationRecord, StudioGenerationRecord.job_id == StudioGenerationJob.id)
                   .where(StudioGenerationRecord.id == run.generation_record_id))
    ctx = _context(s, job)
    if plan["action"] == "COMPOSITE_L0":
        l0 = _l0_panel(s, ctx)
        key, media_hash = composite_clip(storage, run.media_key, storage.get(l0.storage_key), spec, f"studio/qa/derived/{run.id}/composited.mp4")
        derived = {"op": "COMPOSITE_L0", "source_hash": _j(run.derived_from_json)["source_hash"] if run.derived_from_json else run.media_hash,
                   "source_qa_run_id": run.id, "l0_panel_hash": l0.content_hash, "round_no": round_no}
        row = StudioRework(**base, kind="COMPOSITE_L0", status="DONE", affected_json=d.canonical_json({**affected, "derived_media_hash": media_hash}))
        s.add(row)
        s.flush()
        child = start_run(s, p, storage, shot.id, spec=spec, job_id=job.id, round_no=round_no, parent_qa_run_id=run.id, media=(key, media_hash, derived))
        row.result_qa_run_id = child["id"]
        audit(s, p, "rework.composite", "rework", row.id, {"shot": shot.shot_code, "round": round_no})
        s.flush()
        return rework_dict(row)
    compiled = ctx["compiled"]
    try:
        with s.begin_nested():
            result = gen.create_video_job(s, p, shot.id, compiled_prompt_id=compiled.id, environ=environ,
                                          rework={"round": round_no, "parent_job_id": job.id, "qa_run_id": run.id, "reason": reason})
    except StudioError as error:
        row = StudioRework(**base, kind="REGENERATE", status="BLOCKED", affected_json=d.canonical_json({**affected, "blocked_code": error.code}))
        s.add(row)
        audit(s, p, "rework.blocked", "rework", row.id, {"code": error.code})
        s.flush()
        return {**rework_dict(row), "error": {"code": error.code, "message": error.message}}
    resv = s.scalar(select(StudioBudgetReservation.id).where(StudioBudgetReservation.job_id == result["id"]))
    row = StudioRework(**base, kind="REGENERATE", status="GENERATING", job_id=result["id"], reservation_id=resv, affected_json=d.canonical_json(affected))
    s.add(row)
    audit(s, p, "rework.regenerate", "rework", row.id, {"shot": shot.shot_code, "job": result["id"], "round": round_no})
    s.flush()
    return rework_dict(row)


def continue_rework(s: Session, p: Principal, storage: ObjectStorage, rework_id: str) -> dict[str, Any]:
    """After the regeneration job finished, run QA on the new clip (round + 1)."""

    p.require("write")
    row = get_scoped(s, StudioRework, p, rework_id, "REWORK_NOT_FOUND")
    if row.status != "GENERATING":
        return rework_dict(row)
    job = s.get(StudioGenerationJob, row.job_id)
    if job.status in ("FAILED", "CANCELLED", "RESULT_INVALID"):
        row.status, row.updated_at = "BLOCKED", d.now_iso()
        audit(s, p, "rework.blocked", "rework", row.id, {"job_status": job.status})
        return rework_dict(row)
    if job.status != "SUCCEEDED":
        raise StudioError("REWORK_JOB_RUNNING", f"The regeneration job is {job.status}.", 409)
    parent = s.get(StudioQaRun, row.qa_run_id)
    child = start_run(s, p, storage, row.shot_id, spec=_j(parent.spec_json), job_id=job.id, round_no=row.round_no, parent_qa_run_id=parent.id)
    row.result_qa_run_id, row.status, row.updated_at = child["id"], "DONE", d.now_iso()
    s.flush()
    return rework_dict(row)


def decide_escalation(s: Session, p: Principal, storage: ObjectStorage, rework_id: str, *, decision: str, reason: str) -> dict[str, Any]:
    p.require("gate_approve")
    row = get_scoped(s, StudioRework, p, rework_id, "REWORK_NOT_FOUND")
    if row.kind != "ESCALATION" or row.status != "OPEN":
        raise StudioError("ESCALATION_NOT_OPEN", "Only an open escalation can be decided.", 409)
    if decision not in ("CONTINUE", "REPLAN", "ABANDON"):
        raise StudioError("INVALID_DECISION", "decision must be CONTINUE, REPLAN or ABANDON.", 422)
    if not reason.strip():
        raise StudioError("REASON_REQUIRED", "A reason is required.", 422)
    row.decision, row.decided_by, row.decision_reason, row.status, row.updated_at = decision, p.user_id, reason, "DECIDED", d.now_iso()
    audit(s, p, "rework.decision", "rework", row.id, {"decision": decision})
    return rework_dict(row)


def manual_rework(s: Session, p: Principal, storage: ObjectStorage, qa_run_id: str, environ: dict[str, str] | None = None) -> dict[str, Any]:
    """One additional round granted by a person's CONTINUE decision on an escalation for this shot."""

    p.require("write")
    run = get_scoped(s, StudioQaRun, p, qa_run_id, "QA_RUN_NOT_FOUND")
    grant = s.scalars(select(StudioRework).where(StudioRework.shot_id == run.shot_id, StudioRework.kind == "ESCALATION", StudioRework.decision == "CONTINUE")
                      .order_by(StudioRework.created_at.desc())).first()
    if grant is None:
        raise StudioError("NO_CONTINUE_DECISION", "A person must decide CONTINUE on the escalation first.", 409)
    spent = s.scalar(select(func.count()).select_from(StudioRework).where(StudioRework.shot_id == run.shot_id, StudioRework.auto == 0,
                                                                         StudioRework.kind.in_(("REGENERATE", "COMPOSITE_L0")))) or 0
    granted = s.scalar(select(func.count()).select_from(StudioRework).where(StudioRework.shot_id == run.shot_id, StudioRework.kind == "ESCALATION",
                                                                           StudioRework.decision == "CONTINUE")) or 0
    if spent >= granted:
        raise StudioError("NO_CONTINUE_DECISION", "Every granted manual round was already used.", 409)
    return trigger_rework(s, p, storage, qa_run_id, escalation_id=grant.id, environ=environ)


# --------------------------------------------------------------------------- reads for the Quality Lab
def list_runs(s: Session, p: Principal, shot_id: str) -> list[dict[str, Any]]:
    p.require("read")
    get_scoped(s, StudioShot, p, shot_id, "SHOT_NOT_FOUND")
    return [run_dict(r, detail=False) for r in s.scalars(select(StudioQaRun).where(StudioQaRun.shot_id == shot_id, StudioQaRun.workspace_id == p.workspace_id)
                                                          .order_by(StudioQaRun.created_at, StudioQaRun.id))]


def media_bytes(s: Session, p: Principal, storage: ObjectStorage, qa_run_id: str) -> bytes:
    p.require("read")
    row = get_scoped(s, StudioQaRun, p, qa_run_id, "QA_RUN_NOT_FOUND")
    return storage.get(row.media_key)


def list_annotations(s: Session, p: Principal, qa_run_id: str) -> list[dict[str, Any]]:
    from app.studio.delivery.service import annotation_dict
    p.require("read")
    get_scoped(s, StudioQaRun, p, qa_run_id, "QA_RUN_NOT_FOUND")
    return [annotation_dict(r) for r in s.scalars(select(StudioQaAnnotation).where(StudioQaAnnotation.qa_run_id == qa_run_id).order_by(StudioQaAnnotation.created_at))]


def list_reworks(s: Session, p: Principal, campaign_id: str) -> list[dict[str, Any]]:
    p.require("read")
    get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    return [rework_dict(r) for r in s.scalars(select(StudioRework).where(StudioRework.campaign_id == campaign_id).order_by(StudioRework.created_at, StudioRework.id))]


def quality_lab(s: Session, p: Principal, campaign_id: str) -> dict[str, Any]:
    """Everything the Quality Lab / video screening page needs: per shot the candidates, QA state, reworks and the current pick."""

    from app.studio.delivery.service import current_selections
    p.require("read")
    get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    picks = current_selections(s, campaign_id)
    shots = []
    for shot in s.scalars(select(StudioShot).where(StudioShot.campaign_id == campaign_id).order_by(StudioShot.sequence)):
        jobs = list(s.scalars(select(StudioGenerationJob).where(StudioGenerationJob.shot_id == shot.id).order_by(StudioGenerationJob.created_at)))
        runs = list(s.scalars(select(StudioQaRun).where(StudioQaRun.shot_id == shot.id).order_by(StudioQaRun.created_at, StudioQaRun.id)))
        reworks = list(s.scalars(select(StudioRework).where(StudioRework.shot_id == shot.id).order_by(StudioRework.created_at, StudioRework.id)))
        pick = picks.get(shot.id)
        shots.append({"shot_id": shot.id, "shot_code": shot.shot_code, "duration_ms": shot.duration_ms, "aspect": shot.aspect,
                      "jobs": [{"id": j.id, "status": j.status, "prompt_hash": j.prompt_hash, "created_at": j.created_at} for j in jobs],
                      "qa_runs": [run_dict(r, detail=False) for r in runs], "reworks": [rework_dict(r) for r in reworks],
                      "auto_rounds_used": _auto_rounds(s, shot.id), "auto_rounds_max": MAX_AUTO_ROUNDS,
                      "selection": None if pick is None else {"qa_run_id": pick.qa_run_id, "mode": pick.mode, "reason": pick.reason, "media_hash": pick.media_hash}})
    return {"campaign_id": campaign_id, "shots": shots, "ready_for_edl": bool(shots) and all(x["selection"] for x in shots)}
