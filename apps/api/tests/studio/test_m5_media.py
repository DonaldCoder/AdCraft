"""m5 unit tests: deterministic media measurements. Synthetic frames only."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from app.studio.errors import StudioError
from app.studio.media import ffmpeg, labels, vision
from app.studio.qa import checks as chk
from tests.studio import qa_media as qm


def test_ean13_encode_decode_roundtrip_and_validation():
    assert labels.ean13_valid(qm.BARCODE) and not labels.ean13_valid("6901234567893") and not labels.ean13_valid("12")
    assert labels.decode_ean13(labels.render_ean13(qm.BARCODE)) == qm.BARCODE
    with pytest.raises(StudioError):
        labels.ean13_bits("6901234567893")
    assert labels.decode_ean13(Image.new("RGB", (300, 120), "white")) is None


def test_label_warp_keeps_barcode_readable_under_perspective():
    frame = Image.new("RGB", qm.FRAME, (120, 160, 200))
    quad = [(100, 400), (420, 420), (400, 640), (110, 620)]
    out = labels.composite_frame(frame, labels.warp_label(qm.label_image(), quad, qm.FRAME))
    assert labels.decode_ean13(vision.crop(out, (100, 400, 320, 240))) == qm.BARCODE
    assert labels.quad_valid(quad) and not labels.quad_valid(quad[::-1])
    with pytest.raises(StudioError):
        labels.warp_label(qm.label_image(), quad[::-1], qm.FRAME)


def test_vision_measures_discriminate():
    a, b = qm.persona_image(), qm.persona_image((30, 90, 200))
    assert vision.ssim(a, a) > 0.999 and vision.ssim(a, b) < 0.95
    assert vision.hamming(vision.dhash(a), vision.dhash(a)) == 0
    assert vision.delta_e(a, a) < 0.01 and vision.delta_e(a, b) > 30
    assert vision.cosine(vision.layout_descriptor(a), vision.layout_descriptor(a)) > 0.999
    assert vision.cosine(vision.layout_descriptor(a), vision.layout_descriptor(b)) < 0.9
    bg = qm.background_image()
    template = bg.crop(qm.ANCHOR_TEMPLATE_ROI)
    frame = qm.frame_image(anchor_xy=(310, 160))
    x, y, diff = vision.locate(template, frame, qm.ANCHOR_SEARCH)
    assert abs(x - 310) <= 4 and abs(y - 160) <= 4 and diff < 10


def test_roi_validation():
    with pytest.raises(StudioError):
        vision.parse_roi([1, 2, 0, 5], "roi")
    with pytest.raises(StudioError):
        vision.crop(Image.new("RGB", (10, 10)), (5, 5, 10, 10))


def run_checks(tmp_path: Path, clip: bytes, spec: dict, needed=None, engine=qm.StubOcr(), shot_ms=2500):
    path = tmp_path / "c.mp4"
    path.write_bytes(clip)
    refs = {"label": qm.label_image(), "persona": qm.persona_image(), "background": qm.background_image()}
    needed = needed or list(chk.ALL_CHECKS)
    results, frames, _ = chk.run_media_checks(path, {"duration_ms": shot_ms, "aspect": "9:16"}, spec, needed, lambda role: refs[role], engine=engine)
    return {r["code"]: r for r in results}, frames


def test_good_clip_passes_all_deterministic_checks(tmp_path):
    results, frames = run_checks(tmp_path, qm.make_clip(), qm.full_spec())
    assert {k: v["status"] for k, v in results.items()} == {k: "PASS" for k in results}, results
    assert results["LABEL_OCR"]["measured"]["barcode"]["ok"] and results["LABEL_OCR"]["measured"]["ocr"]["matched"] == 2
    assert frames and all(f["frame_id"].startswith("f") for f in frames)


def test_each_defect_is_caught_with_its_own_check(tmp_path):
    spec = qm.full_spec()
    res, _ = run_checks(tmp_path, qm.make_clip(label=False), spec)
    assert res["LABEL_OCR"]["status"] == "FAIL" and "BARCODE_NOT_DECODED" in res["LABEL_OCR"]["problems"]
    assert res["PACKAGING_GEOMETRY"]["status"] == "FAIL"
    res, _ = run_checks(tmp_path, qm.make_clip(persona=(30, 90, 200)), spec)
    assert res["FACE_EMBEDDING"]["status"] == "FAIL" and res["CLOTHING_COLOR"]["status"] == "FAIL" and res["LABEL_OCR"]["status"] == "PASS"
    res, _ = run_checks(tmp_path, qm.make_clip(anchor_xy=(380, 240)), spec)
    assert res["SCENE_ANCHOR"]["status"] == "FAIL" and "ANCHOR_DISPLACED" in res["SCENE_ANCHOR"]["problems"]
    res, _ = run_checks(tmp_path, qm.make_clip(seconds=1.0), spec)
    assert "DURATION_MISMATCH" in res["CONTAINER_PROFILE"]["problems"]
    res, _ = run_checks(tmp_path, qm.make_clip(size=(640, 640)), spec)
    assert "ASPECT_NOT_9_16" in res["CONTAINER_PROFILE"]["problems"]
    res, _ = run_checks(tmp_path, qm.make_clip(audio=True), spec)
    assert res["AUDIO_POLICY"]["status"] == "FAIL"


def test_missing_ocr_engine_or_spec_is_not_run_never_pass(tmp_path):
    res, _ = run_checks(tmp_path, qm.make_clip(), qm.full_spec(), engine=None)
    assert res["LABEL_OCR"]["status"] == "NOT_RUN" and res["LABEL_OCR"]["reason"] == "NO_OCR_ENGINE"
    spec = qm.full_spec()
    del spec["face"]
    res, _ = run_checks(tmp_path, qm.make_clip(), spec)
    assert res["FACE_EMBEDDING"]["status"] == "NOT_RUN" and res["FACE_EMBEDDING"]["reason"] == "NO_SPEC"
    res, _ = run_checks(tmp_path, qm.make_clip(), spec, needed=["CONTAINER_PROFILE"])
    assert res["FACE_EMBEDDING"]["status"] == "SKIPPED"


def test_ocr_missing_field_fails_label(tmp_path):
    res, _ = run_checks(tmp_path, qm.make_clip(), qm.full_spec(), engine=qm.StubOcr("HYDRA CREAM"))
    assert res["LABEL_OCR"]["status"] == "FAIL" and "OCR_FIELD_MISSING" in res["LABEL_OCR"]["problems"]


def test_bad_roi_is_an_error_not_a_pass(tmp_path):
    spec = qm.full_spec(face={"roi": [0, 0, 5000, 5000], "t_ms": 500})
    res, _ = run_checks(tmp_path, qm.make_clip(), spec)
    assert res["FACE_EMBEDDING"]["status"] == "ERROR" and res["FACE_EMBEDDING"]["error_code"] == "ROI_OUT_OF_FRAME"


def test_ffmpeg_probe_rejects_garbage(tmp_path):
    path = tmp_path / "x.mp4"
    path.write_bytes(b"not a video")
    with pytest.raises(StudioError):
        ffmpeg.probe(path)
