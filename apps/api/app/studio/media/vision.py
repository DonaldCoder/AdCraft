"""Pillow-only image measurements for the deterministic QA checks (no numpy/OpenCV dependency)."""

from __future__ import annotations

import io
import math
from typing import Any

from PIL import Image

from app.studio.errors import StudioError

Roi = tuple[int, int, int, int]  # x, y, width, height


def _pixels(image: Image.Image) -> list[Any]:
    getter = getattr(image, "get_flattened_data", None) or image.getdata
    return list(getter())


def load(data: bytes) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as error:
        raise StudioError("IMAGE_UNREADABLE", "Not a readable image.", 422) from error
    return image.convert("RGB")


def to_png(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


def parse_roi(value: Any, name: str) -> Roi:
    if not (isinstance(value, (list, tuple)) and len(value) == 4 and all(isinstance(v, int) for v in value) and value[2] > 0 and value[3] > 0 and value[0] >= 0 and value[1] >= 0):
        raise StudioError("INVALID_ROI", f"{name} must be [x, y, width, height] in non-negative integer pixels.", 422)
    return (value[0], value[1], value[2], value[3])


def crop(image: Image.Image, roi: Roi) -> Image.Image:
    x, y, w, h = roi
    if x + w > image.width or y + h > image.height:
        raise StudioError("ROI_OUT_OF_FRAME", f"ROI {list(roi)} exceeds the {image.width}x{image.height} image.", 422)
    return image.crop((x, y, x + w, y + h))


def dhash(image: Image.Image, size: int = 8) -> int:
    small = image.convert("L").resize((size + 1, size), Image.Resampling.LANCZOS)
    px = _pixels(small)
    bits = 0
    for row in range(size):
        for col in range(size):
            bits = (bits << 1) | (1 if px[row * (size + 1) + col] > px[row * (size + 1) + col + 1] else 0)
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def ssim(a: Image.Image, b: Image.Image, size: int = 64) -> float:
    """Global structural similarity on a size x size grey thumbnail (documented approximation of windowed SSIM)."""

    xa = _pixels(a.convert("L").resize((size, size), Image.Resampling.LANCZOS))
    xb = _pixels(b.convert("L").resize((size, size), Image.Resampling.LANCZOS))
    n = len(xa)
    ma, mb = sum(xa) / n, sum(xb) / n
    va = sum((v - ma) ** 2 for v in xa) / n
    vb = sum((v - mb) ** 2 for v in xb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(xa, xb, strict=True)) / n
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    return ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma ** 2 + mb ** 2 + c1) * (va + vb + c2))


def _lab(rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    def lin(c: float) -> float:
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    x, y, z = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047, 0.2126 * r + 0.7152 * g + 0.0722 * b, (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116

    return 116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))


def mean_rgb(image: Image.Image) -> tuple[float, float, float]:
    px = _pixels(image.resize((16, 16), Image.Resampling.BOX))
    return tuple(sum(p[i] for p in px) / len(px) for i in range(3))  # type: ignore[return-value]


def delta_e(a: Image.Image, b: Image.Image) -> float:
    la, lb = _lab(mean_rgb(a)), _lab(mean_rgb(b))
    return math.dist(la, lb)


def layout_descriptor(image: Image.Image) -> list[float]:
    """4x4 colour-layout vector. A cheap appearance proxy, NOT a face-recognition embedding."""

    px = _pixels(image.resize((4, 4), Image.Resampling.BOX))
    vec = [float(c) for p in px for c in p]
    mean = sum(vec) / len(vec)
    return [v - mean for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 1.0 if na == nb else 0.0
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)


def locate(template: Image.Image, frame: Image.Image, search: Roi, step: int = 4) -> tuple[int, int, float]:
    """Block-match `template` inside `search` (full-frame coordinates). Returns top-left x, y and mean abs difference (0-255)."""

    scale = 4
    x0, y0, sw, sh = search
    area = crop(frame, search).convert("L")
    small_area = area.resize((max(1, sw // scale), max(1, sh // scale)), Image.Resampling.BOX)
    tpl = template.convert("L")
    small_tpl = tpl.resize((max(1, tpl.width // scale), max(1, tpl.height // scale)), Image.Resampling.BOX)
    aw, ah = small_area.size
    tw, th = small_tpl.size
    if tw > aw or th > ah:
        raise StudioError("SEARCH_TOO_SMALL", "The anchor search window is smaller than the anchor template.", 422)
    area_px, tpl_px = _pixels(small_area), _pixels(small_tpl)
    best = (0, 0, 1e9)
    stride = max(1, step // scale)
    for oy in range(0, ah - th + 1, stride):
        for ox in range(0, aw - tw + 1, stride):
            total = 0
            for ty in range(th):
                base = (oy + ty) * aw + ox
                total += sum(abs(area_px[base + tx] - tpl_px[ty * tw + tx]) for tx in range(tw))
            score = total / (tw * th)
            if score < best[2]:
                best = (ox, oy, score)
    return x0 + best[0] * scale, y0 + best[1] * scale, round(best[2], 3)
