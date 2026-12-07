"""Synthetic media for the m5 tests. Everything here is generated in-process; no uploaded or business material is used."""

from __future__ import annotations

import io
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

from app.studio.media import labels

BARCODE = "6901234567892"
FIELDS = ["HYDRA CREAM", "NET 50 G"]
LABEL_ROI = (80, 300, 400, 280)
PERSONA_ROI = (100, 700, 200, 200)
ANCHOR_TEMPLATE_ROI = (40, 40, 80, 80)
ANCHOR_XY = (300, 150)
ANCHOR_SEARCH = (200, 60, 300, 300)
FRAME = (720, 1280)


def png(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


def persona_image(colour=(200, 140, 110)) -> Image.Image:
    image = Image.new("RGB", (200, 200), colour)
    draw = ImageDraw.Draw(image)
    draw.ellipse([50, 30, 150, 150], fill=(colour[0] - 40, colour[1] - 30, colour[2] - 30))
    draw.rectangle([40, 150, 160, 200], fill=(colour[0] // 2, colour[1] // 2, colour[2]))
    return image


def background_image() -> Image.Image:
    image = Image.new("RGB", (400, 400), (90, 120, 150))
    draw = ImageDraw.Draw(image)
    draw.rectangle([40, 40, 120, 120], fill=(230, 60, 40))
    draw.polygon([(60, 100), (100, 100), (80, 50)], fill=(20, 20, 20))
    draw.ellipse([200, 220, 330, 350], fill=(60, 200, 90))
    return image


def label_image() -> Image.Image:
    return labels.render_l0(FIELDS, BARCODE)


def fixture_png(seed: int) -> bytes | None:
    return {31: png(persona_image()), 32: png(background_image()), 33: png(label_image())}.get(seed)


def frame_image(*, label: bool = True, label_image_: Image.Image | None = None, persona=(200, 140, 110), anchor_xy=ANCHOR_XY) -> Image.Image:
    frame = Image.new("RGB", FRAME, (60, 70, 90))
    draw = ImageDraw.Draw(frame)
    for i in range(0, FRAME[1], 160):
        draw.rectangle([0, i, FRAME[0], i + 80], fill=(70, 80, 100))
    bg = background_image().crop(ANCHOR_TEMPLATE_ROI)
    frame.paste(bg, anchor_xy)
    p = persona_image(persona)
    frame.paste(p.resize(PERSONA_ROI[2:]), PERSONA_ROI[:2])
    if label:
        art = label_image_ or label_image()
        frame.paste(art.resize(LABEL_ROI[2:]), LABEL_ROI[:2])
    return frame


def make_clip(*, seconds: float = 2.5, audio: bool = False, size=FRAME, **frame_kwargs) -> bytes:
    frame = frame_image(**frame_kwargs)
    if size != FRAME:
        frame = frame.resize(size)
    with tempfile.TemporaryDirectory() as tmp:
        still, out = Path(tmp) / "f.png", Path(tmp) / "c.mp4"
        frame.save(still)
        cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", "24", "-t", f"{seconds}", "-i", str(still)]
        if audio:
            cmd += ["-f", "lavfi", "-t", f"{seconds}", "-i", "sine=frequency=440:sample_rate=48000"]
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "12"]
        cmd += ["-c:a", "aac", "-shortest"] if audio else ["-an"]
        cmd.append(str(out))
        subprocess.run(cmd, check=True, capture_output=True)
        return out.read_bytes()


def full_spec(**over) -> dict:
    spec = {
        "label": {"roi": list(LABEL_ROI), "t_ms": 1000, "manifest": {"fields": FIELDS, "barcode": BARCODE}},
        "packaging": {"roi": list(LABEL_ROI), "t_ms": 1000, "max_hamming": 20},
        "face": {"roi": list(PERSONA_ROI), "t_ms": 1000, "min_cosine": 0.9},
        "clothing": {"roi": list(PERSONA_ROI), "t_ms": 1000, "max_delta_e": 12},
        "anchor": {"template_roi": list(ANCHOR_TEMPLATE_ROI), "search": list(ANCHOR_SEARCH), "expected_xy": list(ANCHOR_XY), "t_ms": 1000, "tolerance_px": 24},
    }
    spec.update(over)
    return spec


class StubOcr:
    """OCR contract double: returns the text the test says is printed. Not evidence about any real OCR engine."""

    name = "stub-ocr"

    def __init__(self, text: str = " ".join(FIELDS)) -> None:
        self.text = text

    def read(self, image: Image.Image) -> str:
        return self.text
