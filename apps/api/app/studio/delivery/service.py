"""Assemble the selected clips into the 15 s, 1080x1920 cut (design §15-16) and bind it to a manifest + G4 approval.

Label pixels always come from the pinned L0 panel (overlay) and the rendered result is re-verified (barcode + OCR + SSIM);
a failing label gate leaves nothing exportable.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.studio import approvals
from app.studio import domain as d
from app.studio.core import Principal, audit, get_scoped, outbox
from app.studio.errors import StudioError
from app.studio.generation import service as gen
from app.studio.media import ffmpeg, labels, vision
from app.studio.models import (
    StudioApprovalRequest,
    StudioCampaign,
    StudioDelivery,
    StudioEdl,
    StudioGenerationJob,
    StudioGenerationRecord,
    StudioQaRun,
    StudioShot,
    StudioShotSelection,
)
from app.studio.qa import service as qa
from app.studio.qa.dimensions import UNWAIVABLE
from app.studio.storage import ObjectStorage

OUT_W, OUT_H, FPS, SCALE = 1080, 1920, 30, 1.5
BASE_W, BASE_H = 720, 1280
END_CARD_MS = 2000
RENDER_PROFILE = {"container": "mp4", "video": "h264 yuv420p", "audio": "aac stereo 48k", "size": [OUT_W, OUT_H], "fps": FPS, "faststart": True}


def _j(text: str | None) -> Any:
    return json.loads(text) if text else None


# --------------------------------------------------------------------------- selection (Quality Lab "pick a take")
def select_clip(s: Session, p: Principal, qa_run_id: str, *, mode: str, reason: str = "") -> dict[str, Any]:
    if mode != "WAIVER":
        p.require("write")
    run = get_scoped(s, StudioQaRun, p, qa_run_id, "QA_RUN_NOT_FOUND")
    if run.status != "COMPLETE":
        raise StudioError("QA_NOT_COMPLETE", "QA has not completed for this clip.", 409)
    checks = _j(run.checks_json)
    prov = next(c for c in checks if c["code"] == "PROVENANCE")
    if prov["status"] != "PASS":
        raise StudioError("PROVENANCE_FAILED", "A clip with failed provenance can never be selected.", 409, problems=prov.get("problems"))
    if mode == "PASS":
        if run.verdict != "PASSED":
            raise StudioError("QA_NOT_PASSED", f"QA verdict is {run.verdict}; pick WAIVER only if a reviewer accepts the residual risk.", 409)
    elif mode == "WAIVER":
        p.require("gate_approve")
        if not reason.strip():
            raise StudioError("REASON_REQUIRED", "A waiver needs a written reason.", 422)
        if run.verdict in ("BLOCKED", "PENDING"):
            raise StudioError("QA_NOT_WAIVABLE", f"A {run.verdict} run cannot be waived.", 409)
        stuck = sorted(c["code"] for c in checks if c["status"] in ("FAIL", "NOT_RUN", "ERROR") and c["code"] in UNWAIVABLE)
        if stuck:
            raise StudioError("QA_NOT_WAIVABLE", "These checks can never be waived: " + ", ".join(stuck), 409, codes=stuck)
    else:
        raise StudioError("INVALID_MODE", "mode must be PASS or WAIVER.", 422)
    shot = s.get(StudioShot, run.shot_id)
    now = d.now_iso()
    row = StudioShotSelection(id=d.new_id(), workspace_id=p.workspace_id, campaign_id=run.campaign_id, shot_id=run.shot_id, qa_run_id=run.id,
                              generation_record_id=run.generation_record_id, media_hash=run.media_hash, mode=mode, reason=reason, selected_by=p.user_id,
                              created_at=now, updated_at=now)
    s.add(row)
    audit(s, p, "selection.add", "shot", shot.id, {"qa_run": run.id, "mode": mode, "waiver_reason": reason or None})
    s.flush()
    return selection_dict(row)


def selection_dict(row: StudioShotSelection) -> dict[str, Any]:
    return {"id": row.id, "shot_id": row.shot_id, "qa_run_id": row.qa_run_id, "media_hash": row.media_hash, "mode": row.mode, "reason": row.reason,
            "selected_by": row.selected_by, "created_at": row.created_at}


def current_selections(s: Session, campaign_id: str) -> dict[str, StudioShotSelection]:
    out: dict[str, StudioShotSelection] = {}
    for row in s.scalars(select(StudioShotSelection).where(StudioShotSelection.campaign_id == campaign_id).order_by(StudioShotSelection.created_at, StudioShotSelection.id)):
        out[row.shot_id] = row
    return out


def add_annotation(s: Session, p: Principal, qa_run_id: str, *, t_start_ms: int, t_end_ms: int, dimension: str, severity: str, note: str) -> dict[str, Any]:
    from app.studio.models import StudioQaAnnotation
    from app.studio.qa.dimensions import DIMENSIONS, SEVERITIES
    p.require("write")
    run = get_scoped(s, StudioQaRun, p, qa_run_id, "QA_RUN_NOT_FOUND")
    shot = s.get(StudioShot, run.shot_id)
    if dimension not in DIMENSIONS or severity not in SEVERITIES:
        raise StudioError("INVALID_ANNOTATION", "Unknown dimension or severity.", 422)
    if not (0 <= t_start_ms < t_end_ms <= shot.duration_ms):
        raise StudioError("INVALID_ANNOTATION", "The time range must lie inside the shot.", 422)
    now = d.now_iso()
    row = StudioQaAnnotation(id=d.new_id(), workspace_id=p.workspace_id, qa_run_id=run.id, t_start_ms=t_start_ms, t_end_ms=t_end_ms, dimension=dimension,
                             severity=severity, note=note[:1000], author_id=p.user_id, created_at=now, updated_at=now)
    s.add(row)
    audit(s, p, "qa.annotate", "qa_run", run.id, {"dimension": dimension, "severity": severity})
    s.flush()
    return annotation_dict(row)


def annotation_dict(row: Any) -> dict[str, Any]:
    return {"id": row.id, "qa_run_id": row.qa_run_id, "t_start_ms": row.t_start_ms, "t_end_ms": row.t_end_ms, "dimension": row.dimension,
            "severity": row.severity, "note": row.note, "author_id": row.author_id, "created_at": row.created_at}


# --------------------------------------------------------------------------- EDL
def _clip_context(s: Session, run: StudioQaRun) -> dict[str, Any]:
    record = s.get(StudioGenerationRecord, run.generation_record_id)
    job = s.get(StudioGenerationJob, record.job_id)
    ctx = qa._context(s, job)
    return {"record": record, "job": job, "ctx": ctx}


def _cutia_project(campaign: StudioCampaign, clips: list[dict[str, Any]], cues: list[dict[str, Any]], edl_id: str) -> dict[str, Any]:
    """Cutia editor snapshot (schemaVersion 1): one scene, a video track, a subtitle track and an audio track."""

    video = [{"id": f"el-{c['shot_code']}", "type": "video", "mediaId": f"media-{c['shot_code']}", "name": c["shot_code"], "startTime": c["start_ms"] / 1000,
              "duration": (c["end_ms"] - c["start_ms"]) / 1000, "trimStart": 0, "trimEnd": 0} for c in clips]
    text = [{"id": f"cue-{i}", "type": "text", "name": cue["text"], "content": cue["text"], "startTime": cue["start_ms"] / 1000,
             "duration": (cue["end_ms"] - cue["start_ms"]) / 1000} for i, cue in enumerate(cues)]
    return {"schemaVersion": 1, "project": {"metadata": {"id": edl_id, "name": campaign.name}, "currentSceneId": "scene-main",
                                           "settings": {"fps": FPS, "canvasSize": {"width": OUT_W, "height": OUT_H}},
                                           "scenes": [{"id": "scene-main", "name": "Main", "tracks": [
                                               {"id": "track-video", "type": "video", "elements": video},
                                               {"id": "track-text", "type": "text", "elements": text},
                                               {"id": "track-music", "type": "audio", "elements": [{"id": "music-synth", "type": "audio", "name": "synth bed", "startTime": 0, "duration": clips[-1]["end_ms"] / 1000}]}]}]},
            "media": [{"id": f"media-{c['shot_code']}", "type": "video", "name": c["shot_code"], "contentHash": c["media_hash"]} for c in clips]}


def build_edl(s: Session, p: Principal, campaign_id: str) -> dict[str, Any]:
    p.require("write")
    campaign = get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    shots = list(s.scalars(select(StudioShot).where(StudioShot.campaign_id == campaign_id).order_by(StudioShot.sequence)))
    if not shots:
        raise StudioError("NO_SHOTS", "The campaign has no shots.", 409)
    picks = current_selections(s, campaign_id)
    missing = [x.shot_code for x in shots if x.id not in picks]
    if missing:
        raise StudioError("SHOTS_NOT_SELECTED", "Every shot needs a selected clip before an EDL can be built.", 409, shot_codes=missing)
    clips, cues, cursor = [], [], 0
    for shot in shots:
        pick = picks[shot.id]
        run = s.get(StudioQaRun, pick.qa_run_id)
        info = _clip_context(s, run)
        pkg = _j(info["ctx"]["package"].content_json)
        spec = _j(run.spec_json)
        label = spec.get("label") if (pkg.get("label") or {}).get("visible") else None
        l0_ref = next((r for r in info["ctx"]["refs"] if r.get("role") == "label"), None)
        clip = {"shot_code": shot.shot_code, "shot_id": shot.id, "start_ms": cursor, "end_ms": cursor + shot.duration_ms, "qa_run_id": run.id, "media_key": run.media_key,
                "media_hash": run.media_hash, "generation_record_id": run.generation_record_id, "selection_mode": pick.mode, "waiver_reason": pick.reason or None,
                "prompt_hash": info["record"].prompt_hash, "bundle_hash": info["ctx"]["compiled"].bundle_hash, "derived_from": _j(run.derived_from_json),
                "references": _j(info["record"].references_json), "label": ({"roi": label["roi"], "quad": label.get("quad"), "manifest": label["manifest"],
                                                                          "t_ms": int(label.get("t_ms", 0)), "l0": l0_ref} if label else None)}
        clips.append(clip)
        sub = pkg.get("subtitle") or {}
        if sub.get("text"):
            cues.append({"shot_code": shot.shot_code, "lang": sub.get("lang", "en-US"), "text": sub["text"], "start_ms": cursor + 200, "end_ms": cursor + shot.duration_ms - 200})
        cursor += shot.duration_ms
    brief = _j(campaign.brief_json) or {}
    last_pkg = _j(qa._context(s, s.get(StudioGenerationJob, s.get(StudioGenerationRecord, clips[-1]["generation_record_id"]).job_id))["package"].content_json)
    tagline = ((last_pkg.get("subtitle") or {}).get("text") or "").strip()
    product = str(brief.get("product") or "").strip()
    if not product:
        raise StudioError("END_CARD_TEXT_MISSING", "The end card needs the product name from the brief.", 409)
    version = (s.scalar(select(StudioEdl.version_no).where(StudioEdl.campaign_id == campaign_id).order_by(StudioEdl.version_no.desc())) or 0) + 1
    end_card = {"start_ms": cursor - END_CARD_MS, "end_ms": cursor, "shot_code": clips[-1]["shot_code"], "lines": [product] + ([tagline] if tagline else []),
                "source": "brief.product + final shot package subtitle (no invented copy)"}
    content = {"campaign_id": campaign_id, "version_no": version, "output": {"width": OUT_W, "height": OUT_H, "fps": FPS, "duration_ms": cursor, "lang": "en-US", "dialogue": False, "voice_over": False},
               "clips": clips, "subtitles": cues, "end_card": end_card,
               "music": {"source": "SYNTH_TEST_TONE", "licence": "generated in-process by ffmpeg; a placeholder bed, not a licensed production track", "gain_db": -18, "ambience": True}}
    edl_id = d.new_id()
    content["cutia_project"] = _cutia_project(campaign, clips, cues, edl_id)
    chash = d.hash_json(content)
    existing = s.scalars(select(StudioEdl).where(StudioEdl.campaign_id == campaign_id).order_by(StudioEdl.version_no.desc())).first()
    if existing is not None:
        old = _j(existing.content_json)
        old.pop("version_no", None)
        probe = {k: v for k, v in content.items() if k not in ("version_no", "cutia_project")}
        if d.hash_json({k: v for k, v in old.items() if k != "cutia_project"}) == d.hash_json(probe):
            return edl_dict(existing)
    now = d.now_iso()
    row = StudioEdl(id=edl_id, workspace_id=p.workspace_id, campaign_id=campaign_id, version_no=version, content_json=d.canonical_json(content), content_hash=chash,
                    created_by=p.user_id, created_at=now, updated_at=now)
    s.add(row)
    audit(s, p, "edl.create", "edl", row.id, {"version": version, "hash": chash})
    s.flush()
    return edl_dict(row)


def edl_dict(row: StudioEdl) -> dict[str, Any]:
    return {"id": row.id, "campaign_id": row.campaign_id, "version_no": row.version_no, "content_hash": row.content_hash, "content": _j(row.content_json), "created_at": row.created_at}


# --------------------------------------------------------------------------- rendering
def _font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def _text_png(lines: list[str], size: tuple[int, int], *, y_frac: float, px: int, box: bool) -> bytes:
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    font = _font(px)
    heights = [draw.textbbox((0, 0), line, font=font) for line in lines]
    total = sum(b[3] - b[1] + 14 for b in heights)
    y = int(size[1] * y_frac - total / 2)
    for line, box_ in zip(lines, heights, strict=True):
        w, h = box_[2] - box_[0], box_[3] - box_[1]
        x = (size[0] - w) // 2
        if box:
            draw.rectangle([x - 16, y - 8, x + w + 16, y + h + 12], fill=(0, 0, 0, 150))
        draw.text((x, y), line, font=font, fill=(255, 255, 255, 255))
        y += h + 14
    return _png(image)


def _png(image: Image.Image) -> bytes:
    import io
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


def _render_clip(tmp: Path, index: int, clip: dict[str, Any], clip_bytes: bytes, l0_png: bytes | None, cues: list[dict[str, Any]], end_card: dict[str, Any] | None) -> Path:
    src, out = tmp / f"in{index}.mp4", tmp / f"clip{index}.mp4"
    src.write_bytes(clip_bytes)
    inputs = ["-i", str(src)]
    chain = [f"[0:v]scale={BASE_W}:{BASE_H}:flags=lanczos,setsar=1,fps={FPS},format=yuv420p[v0]"]
    last, n = "v0", 0
    duration_s = (clip["end_ms"] - clip["start_ms"]) / 1000

    def add_overlay(png: bytes, start: float | None = None, end: float | None = None) -> None:
        nonlocal last, n
        n += 1
        path = tmp / f"ov{index}_{n}.png"
        path.write_bytes(png)
        inputs.extend(["-i", str(path)])
        gate = f":enable='between(t,{start:.3f},{end:.3f})'" if start is not None else ""
        chain.append(f"[{last}][{n}:v]overlay=0:0:format=auto{gate}[v{n}]")
        last = f"v{n}"

    if clip.get("label") and l0_png:
        lab = clip["label"]
        quad = [tuple(x) for x in lab["quad"]] if lab.get("quad") else labels.quad_from_roi(tuple(lab["roi"]))
        add_overlay(_png(labels.warp_label(vision.load(l0_png), quad, (BASE_W, BASE_H))))
    for cue in cues:
        if cue["shot_code"] == clip["shot_code"]:
            add_overlay(_text_png([cue["text"]], (BASE_W, BASE_H), y_frac=0.82, px=40, box=True),
                        (cue["start_ms"] - clip["start_ms"]) / 1000, (cue["end_ms"] - clip["start_ms"]) / 1000)
    if end_card and end_card["shot_code"] == clip["shot_code"]:
        add_overlay(_text_png(end_card["lines"], (BASE_W, BASE_H), y_frac=0.45, px=54, box=True), max(0.0, (end_card["start_ms"] - clip["start_ms"]) / 1000), duration_s)
    chain.append(f"[{last}]trim=duration={duration_s:.3f},setpts=PTS-STARTPTS[vout]")
    done = ffmpeg.run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(chain), "-map", "[vout]", "-an", "-c:v", "libx264", "-preset", "veryfast",
                       "-crf", "14", "-pix_fmt", "yuv420p", "-r", str(FPS), str(out)], timeout=600)
    if done.returncode != 0:
        raise StudioError("RENDER_FAILED", f"ffmpeg failed on {clip['shot_code']}.", 502, stderr=done.stderr.decode(errors="replace")[-400:])
    return out


def _concat_with_music(tmp: Path, parts: list[Path], duration_s: float, music: dict[str, Any]) -> bytes:
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in parts))
    tone = "0.12*sin(2*PI*220*t)+0.08*sin(2*PI*277.18*t)+0.07*sin(2*PI*329.63*t)"
    gain = 10 ** (music["gain_db"] / 20)
    audio = f"[1:a]volume={gain:.4f},afade=t=in:d=0.5,afade=t=out:st={duration_s - 1:.2f}:d=1[bed]"
    amb = "[2:a]lowpass=f=900,volume=0.02[amb]"
    chain = f"{audio};{amb};[bed][amb]amix=inputs=2:normalize=0[a]"
    out = tmp / "final.mp4"
    done = ffmpeg.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                       "-f", "lavfi", "-t", f"{duration_s:.3f}", "-i", f"aevalsrc={tone}:s=48000:c=stereo",
                       "-f", "lavfi", "-t", f"{duration_s:.3f}", "-i", "anoisesrc=color=pink:sample_rate=48000:amplitude=0.5",
                       "-filter_complex", f"[0:v]scale={OUT_W}:{OUT_H}:flags=lanczos,setsar=1,format=yuv420p[v];{chain}",
                       "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(FPS),
                       "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", f"{duration_s:.3f}", "-movflags", "+faststart", str(out)], timeout=900)
    if done.returncode != 0:
        raise StudioError("RENDER_FAILED", "ffmpeg failed while assembling the cut.", 502, stderr=done.stderr.decode(errors="replace")[-400:])
    return out.read_bytes()


# Lower than the per-clip QA threshold (0.85): the final file is re-encoded twice and upscaled 1.5x, which softens text edges.
# Barcode decoding and OCR stay strict; SSIM only catches a wrong or missing label.
LABEL_GATE_MIN_SSIM = 0.75


def label_gate(final: Path, edl: dict[str, Any], l0_images: dict[str, Image.Image]) -> list[dict[str, Any]]:
    """Re-verify the label on the *rendered* 1080x1920 file: barcode must decode, OCR fields 100 %, SSIM against the L0 artwork."""

    engine = labels.get_ocr_engine()
    results = []
    for clip in edl["clips"]:
        lab = clip.get("label")
        if not lab:
            continue
        mid = clip["start_ms"] + (clip["end_ms"] - clip["start_ms"]) // 2
        frame = vision.load(ffmpeg.extract_frame(final, mid))
        x, y, w, h = (round(v * SCALE) for v in lab["roi"])
        region = vision.crop(frame, (x, y, w, h))
        quad = [tuple(v * SCALE for v in pt) for pt in lab["quad"]] if lab.get("quad") else labels.quad_from_roi((x, y, w, h))
        expected_full = labels.warp_label(l0_images[clip["shot_code"]], quad, frame.size)
        expected = vision.crop(labels.composite_frame(Image.new("RGB", frame.size, (255, 255, 255)), expected_full), (x, y, w, h))
        outcome = labels.verify_label(region, expected, lab["manifest"], engine)
        problems = []
        if outcome["ssim"] < LABEL_GATE_MIN_SSIM:
            problems.append("LABEL_SSIM_LOW")
        ocr = outcome.get("ocr")
        if ocr and ocr["status"] == "RUN" and ocr["matched"] != ocr["total"]:
            problems.append("OCR_FIELD_MISSING")
        if outcome.get("barcode") and not outcome["barcode"]["ok"]:
            problems.append("BARCODE_NOT_DECODED")
        status = "FAIL" if problems else ("NOT_RUN" if ocr and ocr["status"] == "NOT_RUN" else "PASS")
        results.append({"shot_code": clip["shot_code"], "t_ms": mid, "status": status, "problems": problems, "measured": outcome})
    return results


def render(s: Session, p: Principal, storage: ObjectStorage, edl_id: str) -> dict[str, Any]:
    p.require("write")
    edl_row = get_scoped(s, StudioEdl, p, edl_id, "EDL_NOT_FOUND")
    edl = _j(edl_row.content_json)
    prior = s.scalar(select(StudioDelivery).where(StudioDelivery.edl_id == edl_row.id, StudioDelivery.status != "FAILED"))
    if prior is not None:
        return delivery_dict(s, prior)
    clip_bytes: dict[str, bytes] = {}
    l0_png: dict[str, bytes] = {}
    for clip in edl["clips"]:
        run = s.get(StudioQaRun, clip["qa_run_id"])
        info = _clip_context(s, run)
        prov = provenance_recheck(s, storage, run, info)
        if prov:
            return _failed(s, p, edl_row, "PROVENANCE_RECHECK_FAILED", {"shot_code": clip["shot_code"], "problems": prov})
        data = storage.get(clip["media_key"])
        if d.sha256_bytes(data) != clip["media_hash"]:
            return _failed(s, p, edl_row, "CLIP_HASH_MISMATCH", {"shot_code": clip["shot_code"]})
        clip_bytes[clip["shot_code"]] = data
        if clip.get("label"):
            panel = qa._l0_panel(s, info["ctx"])
            l0_png[clip["shot_code"]] = storage.get(panel.storage_key)
    try:
        with ffmpeg.tempdir() as tmp:
            parts = [_render_clip(tmp, i, clip, clip_bytes[clip["shot_code"]], l0_png.get(clip["shot_code"]), edl["subtitles"], edl["end_card"])
                     for i, clip in enumerate(edl["clips"])]
            final_bytes = _concat_with_music(tmp, parts, edl["output"]["duration_ms"] / 1000, edl["music"])
            final = tmp / "verify.mp4"
            final.write_bytes(final_bytes)
            probe = ffmpeg.summarize(ffmpeg.probe(final))
            gate = label_gate(final, edl, {k: vision.load(v) for k, v in l0_png.items()})
    except StudioError as error:
        return _failed(s, p, edl_row, error.code, {"message": error.message})
    problems = []
    if (probe.get("width"), probe.get("height")) != (OUT_W, OUT_H):
        problems.append("OUTPUT_SIZE")
    if abs(probe["duration_ms"] - edl["output"]["duration_ms"]) > 150:
        problems.append("OUTPUT_DURATION")
    if probe.get("audio_streams") != 1:
        problems.append("OUTPUT_AUDIO")
    if problems:
        return _failed(s, p, edl_row, "OUTPUT_PROFILE_INVALID", {"problems": problems, "probe": probe})
    bad = [g for g in gate if g["status"] != "PASS"]
    if bad:
        return _failed(s, p, edl_row, "LABEL_GATE_FAILED", {"label_gate": gate}, probe=probe)
    final_hash = d.sha256_bytes(final_bytes)
    row_id = d.new_id()
    key = f"studio/deliveries/{row_id}/final.mp4"
    storage.put(key, final_bytes)
    campaign = s.get(StudioCampaign, edl_row.campaign_id)
    manifest = {"delivery_id": row_id, "campaign_id": edl_row.campaign_id, "edl_id": edl_row.id, "edl_hash": edl_row.content_hash,
                "output": {"width": OUT_W, "height": OUT_H, "duration_ms": probe["duration_ms"], "fps": FPS, "final_hash": final_hash, "size_bytes": len(final_bytes)},
                "render": {"profile": RENDER_PROFILE, "ffmpeg": ffmpeg.version(), "music": edl["music"]},
                "clips": [{k: c[k] for k in ("shot_code", "start_ms", "end_ms", "media_hash", "generation_record_id", "prompt_hash", "bundle_hash", "references",
                                              "qa_run_id", "selection_mode", "waiver_reason", "derived_from")} for c in edl["clips"]],
                "label_gate": gate, "subtitles": edl["subtitles"], "end_card": edl["end_card"],
                "budget": gen.budget_summary(s, campaign.id),
                "notes": ["Generated from synthetic or authorised test material unless the campaign states otherwise.",
                          "Automated checks do not replace G4 human review and do not validate real advertising effectiveness."]}
    manifest_hash = d.hash_json(manifest)
    now = d.now_iso()
    row = StudioDelivery(id=row_id, workspace_id=p.workspace_id, campaign_id=edl_row.campaign_id, edl_id=edl_row.id, status="RENDERED", output_key=key, final_hash=final_hash,
                         size_bytes=len(final_bytes), probe_json=d.canonical_json(probe), label_gate_json=d.canonical_json(gate), manifest_json=d.canonical_json(manifest),
                         manifest_hash=manifest_hash, created_by=p.user_id, created_at=now, updated_at=now)
    s.add(row)
    audit(s, p, "delivery.render", "delivery", row.id, {"final_hash": final_hash, "manifest_hash": manifest_hash})
    outbox(s, p, "delivery", row.id, "delivery.rendered", {"final_hash": final_hash})
    s.flush()
    return delivery_dict(s, row)


def provenance_recheck(s: Session, storage: ObjectStorage, run: StudioQaRun, info: dict[str, Any]) -> list[str]:
    derived = _j(run.derived_from_json)
    result = qa.provenance_check(s, storage, info["job"], info["record"], info["ctx"], run.media_hash, derived)
    return result["problems"]


def _failed(s: Session, p: Principal, edl_row: StudioEdl, code: str, detail: dict[str, Any], probe: dict[str, Any] | None = None) -> dict[str, Any]:
    now = d.now_iso()
    row = StudioDelivery(id=d.new_id(), workspace_id=p.workspace_id, campaign_id=edl_row.campaign_id, edl_id=edl_row.id, status="FAILED", error_code=code,
                         probe_json=d.canonical_json(probe or {}), label_gate_json=d.canonical_json(detail.get("label_gate", [])),
                         manifest_json=d.canonical_json({"failure": detail}), created_by=p.user_id, created_at=now, updated_at=now)
    s.add(row)
    audit(s, p, "delivery.failed", "delivery", row.id, {"code": code})
    s.flush()
    return delivery_dict(s, row)


# --------------------------------------------------------------------------- G4
def delivery_dict(s: Session, row: StudioDelivery) -> dict[str, Any]:
    return {"id": row.id, "campaign_id": row.campaign_id, "edl_id": row.edl_id, "status": row.status, "error_code": row.error_code, "final_hash": row.final_hash,
            "size_bytes": row.size_bytes, "probe": _j(row.probe_json), "label_gate": _j(row.label_gate_json), "manifest": _j(row.manifest_json),
            "manifest_hash": row.manifest_hash, "g4_request_id": row.g4_request_id, "created_by": row.created_by, "finalized_by": row.finalized_by,
            "finalized_at": row.finalized_at, "created_at": row.created_at}


def request_g4(s: Session, p: Principal, delivery_id: str) -> dict[str, Any]:
    p.require("write")
    row = get_scoped(s, StudioDelivery, p, delivery_id, "DELIVERY_NOT_FOUND")
    if row.status not in ("RENDERED", "G4_PENDING", "G4_REJECTED"):
        raise StudioError("DELIVERY_NOT_REQUESTABLE", f"A {row.status} delivery cannot be sent to G4.", 409)
    req = approvals.request_approval(s, p, gate_code="G4", artifact_type="EXTERNAL_ARTIFACT", artifact_version_id=row.id, campaign_id=row.campaign_id,
                                     external={"artifact_id": row.id, "content_hash": row.manifest_hash, "produced_by": row.created_by})
    row.g4_request_id, row.status, row.updated_at = req["id"], "G4_PENDING", d.now_iso()
    s.flush()
    return {"delivery": delivery_dict(s, row), "approval": req}


def finalize(s: Session, p: Principal, storage: ObjectStorage, delivery_id: str) -> dict[str, Any]:
    p.require("write")
    row = get_scoped(s, StudioDelivery, p, delivery_id, "DELIVERY_NOT_FOUND")
    if row.status == "FINAL":
        return delivery_dict(s, row)
    if not row.g4_request_id:
        raise StudioError("G4_NOT_REQUESTED", "Request G4 review first.", 409)
    req = s.get(StudioApprovalRequest, row.g4_request_id)
    if req.status == "REJECTED":
        row.status, row.updated_at = "G4_REJECTED", d.now_iso()
        return delivery_dict(s, row)
    if req.status != "APPROVED" or req.content_hash != row.manifest_hash or req.artifact_version_id != row.id:
        raise StudioError("G4_NOT_APPROVED", "G4 has not approved this exact manifest.", 409, approval_status=req.status)
    if d.hash_json(_j(row.manifest_json)) != row.manifest_hash or d.sha256_bytes(storage.get(row.output_key)) != row.final_hash:
        raise StudioError("DELIVERY_TAMPERED", "Stored delivery no longer matches its manifest.", 409)
    edl = _j(s.get(StudioEdl, row.edl_id).content_json)
    for clip in edl["clips"]:
        run = s.get(StudioQaRun, clip["qa_run_id"])
        problems = provenance_recheck(s, storage, run, _clip_context(s, run))
        if problems:
            raise StudioError("PROVENANCE_RECHECK_FAILED", "Rights or provenance changed after approval.", 409, shot_code=clip["shot_code"], problems=problems)
    row.status, row.finalized_by, row.finalized_at, row.updated_at = "FINAL", p.user_id, d.now_iso(), d.now_iso()
    audit(s, p, "delivery.final", "delivery", row.id, {"final_hash": row.final_hash})
    outbox(s, p, "delivery", row.id, "delivery.final", {"final_hash": row.final_hash})
    s.flush()
    return delivery_dict(s, row)


def download(s: Session, p: Principal, storage: ObjectStorage, delivery_id: str) -> bytes:
    p.require("read")
    row = get_scoped(s, StudioDelivery, p, delivery_id, "DELIVERY_NOT_FOUND")
    if row.status != "FINAL":
        raise StudioError("DELIVERY_NOT_FINAL", "Only a G4-approved delivery can be downloaded.", 409, delivery_status=row.status)
    data = storage.get(row.output_key)
    if d.sha256_bytes(data) != row.final_hash:
        raise StudioError("DELIVERY_TAMPERED", "Stored bytes do not match the final hash.", 409)
    return data


def list_deliveries(s: Session, p: Principal, campaign_id: str) -> list[dict[str, Any]]:
    p.require("read")
    get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    return [delivery_dict(s, r) for r in s.scalars(select(StudioDelivery).where(StudioDelivery.campaign_id == campaign_id).order_by(StudioDelivery.created_at))]


def latest_edl(s: Session, p: Principal, campaign_id: str) -> dict[str, Any]:
    p.require("read")
    get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    row = s.scalars(select(StudioEdl).where(StudioEdl.campaign_id == campaign_id).order_by(StudioEdl.version_no.desc())).first()
    if row is None:
        raise StudioError("EDL_NOT_FOUND", "No EDL has been built yet.", 404)
    return edl_dict(row)
