"""Deterministic QA checks over one clip. Pure with respect to the database: callers pass in already-resolved inputs."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from PIL import Image

from app.studio.errors import StudioError
from app.studio.media import ffmpeg, labels, vision
from app.studio.qa.dimensions import ALL_CHECKS

Reference = Callable[[str], Image.Image]  # role -> exact pinned reference image


class FaceEmbedder(Protocol):
    name: str

    def embed(self, image: Image.Image) -> list[float]: ...


class LayoutEmbedder:
    name = "colour-layout-v1 (appearance proxy, NOT a face-recognition model)"

    def embed(self, image: Image.Image) -> list[float]:
        return vision.layout_descriptor(image)


EMBEDDERS: dict[str, FaceEmbedder] = {}


def get_embedder() -> FaceEmbedder:
    return EMBEDDERS.get("default") or LayoutEmbedder()


class Frames:
    """Lazily extracts evidence frames; every distinct timestamp becomes one stable frame id."""

    def __init__(self, path: Path, duration_ms: int) -> None:
        self.path, self.duration_ms = path, duration_ms
        self._png: dict[int, bytes] = {}

    def at(self, t_ms: int) -> tuple[str, Image.Image]:
        t_ms = max(0, min(int(t_ms), max(0, self.duration_ms - 40)))
        if t_ms not in self._png:
            self._png[t_ms] = ffmpeg.extract_frame(self.path, t_ms)
        return f"f{t_ms}", vision.load(self._png[t_ms])

    def listing(self) -> list[dict[str, Any]]:
        return [{"frame_id": f"f{t}", "t_ms": t} for t in sorted(self._png)]

    def png(self, t_ms: int) -> bytes:
        return self._png[t_ms]


def _result(code: str, status: str, **extra: Any) -> dict[str, Any]:
    meta = ALL_CHECKS[code]
    return {"code": code, "status": status, "dimension": meta["dimension"], "severity": meta["severity"] if status in ("FAIL", "ERROR") else "INFO",
            "repair": meta["repair"], **extra}


def _guard(code: str, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return fn()
    except StudioError as error:
        return _result(code, "ERROR", error_code=error.code, detail=error.message, evidence_frame_ids=[])


def container_profile(path: Path, shot: dict[str, Any], summary: dict[str, Any]) -> dict[str, Any]:
    problems = []
    if not summary.get("has_video"):
        problems.append("NO_VIDEO_STREAM")
    else:
        if abs(summary["width"] * 16 - summary["height"] * 9) > max(summary["width"], 1) * 0.16:
            problems.append("ASPECT_NOT_9_16")
        if abs(summary["duration_ms"] - shot["duration_ms"]) > 250:
            problems.append("DURATION_MISMATCH")
    return _result("CONTAINER_PROFILE", "FAIL" if problems else "PASS", measured={k: summary.get(k) for k in ("width", "height", "duration_ms", "codec", "fps")},
                   expected={"aspect": "9:16", "duration_ms": shot["duration_ms"], "duration_tolerance_ms": 250}, problems=problems, evidence_frame_ids=[])


def frame_integrity(path: Path, summary: dict[str, Any]) -> dict[str, Any]:
    stats = ffmpeg.black_and_freeze(path)
    duration_s = max(summary.get("duration_ms", 0) / 1000, 0.001)
    problems = []
    if stats["black_s"] > 0.2:
        problems.append("BLACK_FRAMES")
    if stats["freeze_s"] > 0.6 * duration_s and stats["freeze_s"] > 0.8:
        problems.append("FROZEN_VIDEO")
    return _result("FRAME_INTEGRITY", "FAIL" if problems else "PASS", measured=stats, expected={"max_black_s": 0.2, "max_freeze_ratio": 0.6}, problems=problems, evidence_frame_ids=[])


def audio_policy(path: Path, summary: dict[str, Any]) -> dict[str, Any]:
    if not summary.get("audio_streams"):
        return _result("AUDIO_POLICY", "PASS", measured={"audio_streams": 0}, problems=[], evidence_frame_ids=[])
    peak = ffmpeg.audio_peak_db(path)
    loud = peak is None or peak > -50.0
    return _result("AUDIO_POLICY", "FAIL" if loud else "PASS", measured={"audio_streams": summary["audio_streams"], "peak_db": peak},
                   expected={"rule": "no dialogue/VO: generated clip audio must be absent or silent (<= -50 dB)"},
                   problems=["GENERATED_AUDIO_PRESENT"] if loud else [], evidence_frame_ids=[])


def label_ocr(frames: Frames, spec: dict[str, Any], l0: Image.Image, engine: labels.OcrEngine | None) -> dict[str, Any]:
    roi = vision.parse_roi(spec.get("roi"), "label.roi")
    manifest = spec.get("manifest") or {}
    if not (manifest.get("fields") or manifest.get("barcode")):
        raise StudioError("LABEL_MANIFEST_EMPTY", "label.manifest needs fields and/or a barcode.", 422)
    quad = [tuple(p) for p in spec["quad"]] if spec.get("quad") else labels.quad_from_roi(roi)
    frame_id, frame = frames.at(int(spec.get("t_ms", 0)))
    region = vision.crop(frame, roi)
    expected_full = labels.warp_label(l0, quad, frame.size)
    expected = vision.crop(labels.composite_frame(Image.new("RGB", frame.size, (255, 255, 255)), expected_full), roi)
    outcome = labels.verify_label(region, expected, manifest, engine)
    ssim_min = float(spec.get("min_ssim", 0.85))
    problems = []
    if outcome["ssim"] < ssim_min:
        problems.append("LABEL_SSIM_LOW")
    ocr = outcome.get("ocr")
    if ocr and ocr["status"] == "RUN" and ocr["matched"] != ocr["total"]:
        problems.append("OCR_FIELD_MISSING")
    if outcome.get("barcode") and not outcome["barcode"]["ok"]:
        problems.append("BARCODE_NOT_DECODED")
    status = "FAIL" if problems else ("NOT_RUN" if ocr and ocr["status"] == "NOT_RUN" else "PASS")
    return _result("LABEL_OCR", status, measured=outcome, expected={"ocr_fields": "100%", "barcode": "must decode", "min_ssim": ssim_min}, problems=problems,
                   evidence_frame_ids=[frame_id], roi=list(roi), t_ms=int(spec.get("t_ms", 0)),
                   **({"reason": ocr["reason"]} if status == "NOT_RUN" and ocr else {}))


def packaging_geometry(frames: Frames, spec: dict[str, Any], reference: Image.Image) -> dict[str, Any]:
    roi = vision.parse_roi(spec.get("roi"), "packaging.roi")
    frame_id, frame = frames.at(int(spec.get("t_ms", 0)))
    ref = vision.crop(reference, vision.parse_roi(spec["ref_roi"], "packaging.ref_roi")) if spec.get("ref_roi") else reference
    distance = vision.hamming(vision.dhash(vision.crop(frame, roi)), vision.dhash(ref))
    limit = int(spec.get("max_hamming", 14))
    return _result("PACKAGING_GEOMETRY", "FAIL" if distance > limit else "PASS", measured={"hamming": distance, "hash": "dhash-64"}, expected={"max_hamming": limit},
                   problems=["PACKAGING_GEOMETRY_DRIFT"] if distance > limit else [], evidence_frame_ids=[frame_id], roi=list(roi), t_ms=int(spec.get("t_ms", 0)))


def face_embedding(frames: Frames, spec: dict[str, Any], reference: Image.Image, embedder: FaceEmbedder) -> dict[str, Any]:
    roi = vision.parse_roi(spec.get("roi"), "face.roi")
    frame_id, frame = frames.at(int(spec.get("t_ms", 0)))
    ref = vision.crop(reference, vision.parse_roi(spec["ref_roi"], "face.ref_roi")) if spec.get("ref_roi") else reference
    similarity = vision.cosine(embedder.embed(vision.crop(frame, roi)), embedder.embed(ref))
    floor = float(spec.get("min_cosine", 0.85))
    return _result("FACE_EMBEDDING", "FAIL" if similarity < floor else "PASS", measured={"cosine": round(similarity, 4), "embedder": embedder.name},
                   expected={"min_cosine": floor}, problems=["IDENTITY_DRIFT"] if similarity < floor else [], evidence_frame_ids=[frame_id], roi=list(roi), t_ms=int(spec.get("t_ms", 0)))


def clothing_color(frames: Frames, spec: dict[str, Any], reference: Image.Image) -> dict[str, Any]:
    roi = vision.parse_roi(spec.get("roi"), "clothing.roi")
    frame_id, frame = frames.at(int(spec.get("t_ms", 0)))
    ref = vision.crop(reference, vision.parse_roi(spec["ref_roi"], "clothing.ref_roi")) if spec.get("ref_roi") else reference
    delta = vision.delta_e(vision.crop(frame, roi), ref)
    limit = float(spec.get("max_delta_e", 15))
    return _result("CLOTHING_COLOR", "FAIL" if delta > limit else "PASS", measured={"delta_e76": round(delta, 3)}, expected={"max_delta_e76": limit},
                   problems=["WARDROBE_COLOR_DRIFT"] if delta > limit else [], evidence_frame_ids=[frame_id], roi=list(roi), t_ms=int(spec.get("t_ms", 0)))


def scene_anchor(frames: Frames, spec: dict[str, Any], reference: Image.Image) -> dict[str, Any]:
    template = vision.crop(reference, vision.parse_roi(spec.get("template_roi"), "anchor.template_roi"))
    search = vision.parse_roi(spec.get("search"), "anchor.search")
    expected = spec.get("expected_xy")
    if not (isinstance(expected, list) and len(expected) == 2):
        raise StudioError("INVALID_ROI", "anchor.expected_xy must be [x, y].", 422)
    frame_id, frame = frames.at(int(spec.get("t_ms", 0)))
    x, y, diff = vision.locate(template, frame, search)
    offset = max(abs(x - expected[0]), abs(y - expected[1]))
    tolerance, max_diff = int(spec.get("tolerance_px", 48)), float(spec.get("max_diff", 40))
    problems = (["ANCHOR_DISPLACED"] if offset > tolerance else []) + (["ANCHOR_NOT_FOUND"] if diff > max_diff else [])
    return _result("SCENE_ANCHOR", "FAIL" if problems else "PASS", measured={"found_xy": [x, y], "offset_px": offset, "mean_abs_diff": diff},
                   expected={"xy": expected, "tolerance_px": tolerance, "max_diff": max_diff}, problems=problems, evidence_frame_ids=[frame_id], t_ms=int(spec.get("t_ms", 0)))


def run_media_checks(path: Path, shot: dict[str, Any], spec: dict[str, Any], needed: list[str], reference: Reference, *,
                     engine: labels.OcrEngine | None, embedder: FaceEmbedder | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    summary = ffmpeg.summarize(ffmpeg.probe(path))
    frames = Frames(path, summary.get("duration_ms", shot["duration_ms"]))
    embedder = embedder or get_embedder()
    results = [_guard("CONTAINER_PROFILE", lambda: container_profile(path, shot, summary)),
               _guard("FRAME_INTEGRITY", lambda: frame_integrity(path, summary)),
               _guard("AUDIO_POLICY", lambda: audio_policy(path, summary))]
    runners: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
        "LABEL_OCR": lambda s: label_ocr(frames, s, reference("label"), engine),
        "PACKAGING_GEOMETRY": lambda s: packaging_geometry(frames, s, reference("label")),
        "FACE_EMBEDDING": lambda s: face_embedding(frames, s, reference("persona"), embedder),
        "CLOTHING_COLOR": lambda s: clothing_color(frames, s, reference("persona")),
        "SCENE_ANCHOR": lambda s: scene_anchor(frames, s, reference("background")),
    }
    key = {"LABEL_OCR": "label", "PACKAGING_GEOMETRY": "packaging", "FACE_EMBEDDING": "face", "CLOTHING_COLOR": "clothing", "SCENE_ANCHOR": "anchor"}
    for code, run in runners.items():
        entry = spec.get(key[code])
        if entry:
            results.append(_guard(code, lambda run=run, entry=entry: run(entry)))
        elif code in needed:
            results.append(_result(code, "NOT_RUN", reason="NO_SPEC", detail=f"The shot requires {code} but the QA spec has no '{key[code]}' section.", evidence_frame_ids=[]))
        else:
            results.append(_result(code, "SKIPPED", reason="NOT_REQUIRED", evidence_frame_ids=[]))
    for t in spec.get("frame_times_ms") or [int(summary.get("duration_ms", 0) * f) for f in (0.1, 0.5, 0.9)]:
        frames.at(int(t))
    return results, frames.listing(), {"summary": summary, "frames": frames}
