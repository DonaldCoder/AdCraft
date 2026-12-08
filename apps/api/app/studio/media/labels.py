"""Label fidelity tools: L0 rasterisation, perspective compositing, EAN-13 encode/decode and pluggable OCR.

Package text is never generated: the delivered pixels come from the L0 artwork (design §14). OCR and barcode checks gate the result.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
from typing import Any, Protocol

from PIL import Image, ImageDraw, ImageFont

from app.studio.errors import StudioError

L_CODES = ["0001101", "0011001", "0010011", "0111101", "0100011", "0110001", "0101111", "0111011", "0110111", "0001011"]
R_CODES = ["".join("1" if c == "0" else "0" for c in code) for code in L_CODES]
G_CODES = [code[::-1] for code in R_CODES]
PARITY = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG", "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"]


def ean13_check_digit(first12: str) -> str:
    total = sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(first12))
    return str((10 - total % 10) % 10)


def ean13_valid(code: str) -> bool:
    return bool(re.fullmatch(r"\d{13}", code)) and ean13_check_digit(code[:12]) == code[12]


def ean13_bits(code: str) -> str:
    if not ean13_valid(code):
        raise StudioError("INVALID_BARCODE", "EAN-13 needs 13 digits with a correct check digit.", 422)
    parity = PARITY[int(code[0])]
    left = "".join((L_CODES if p == "L" else G_CODES)[int(c)] for p, c in zip(parity, code[1:7], strict=True))
    right = "".join(R_CODES[int(c)] for c in code[7:])
    return "101" + left + "01010" + right + "101"


def render_ean13(code: str, module_px: int = 3, height: int = 110, quiet: int = 10) -> Image.Image:
    bits = ean13_bits(code)
    image = Image.new("L", ((len(bits) + 2 * quiet) * module_px, height), 255)
    draw = ImageDraw.Draw(image)
    for i, bit in enumerate(bits):
        if bit == "1":
            draw.rectangle([(i + quiet) * module_px, 0, (i + quiet + 1) * module_px - 1, height - 1], fill=0)
    return image.convert("RGB")


def decode_ean13(image: Image.Image) -> str | None:
    """Scan several horizontal lines; return the first line that decodes with a valid check digit."""

    grey = image.convert("L")
    width, height = grey.size
    for fraction in (0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8):
        y = min(height - 1, int(height * fraction))
        row = [grey.getpixel((x, y)) for x in range(width)]
        low, high = min(row), max(row)
        if high - low < 60:
            continue
        threshold = (low + high) / 2
        dark = [1 if v < threshold else 0 for v in row]
        runs: list[tuple[int, int, int]] = []
        start = 0
        for x in range(1, width + 1):
            if x == width or dark[x] != dark[start]:
                runs.append((dark[start], start, x - start))
                start = x
        dark_runs = [r for r in runs if r[0] == 1]
        if len(dark_runs) < 30:
            continue
        # the symbol spans 95 modules from the first bar to the end of the last bar; estimate the module from that span
        end_x = dark_runs[-1][1] + dark_runs[-1][2]
        for start_index in range(min(3, len(dark_runs) - 1)):
            x0 = dark_runs[start_index][1]
            module = (end_x - x0) / 95
            if module < 1:
                continue
            bits = "".join(str(dark[min(width - 1, int(x0 + (k + 0.5) * module))]) for k in range(95))
            decoded = _decode_bits(bits)
            if decoded:
                return decoded
    return None


def _decode_bits(bits: str) -> str | None:
    if bits[:3] != "101" or bits[45:50] != "01010" or bits[92:] != "101":
        return None
    digits, parity = [], ""
    for i in range(6):
        chunk = bits[3 + 7 * i: 10 + 7 * i]
        if chunk in L_CODES:
            digits.append(str(L_CODES.index(chunk)))
            parity += "L"
        elif chunk in G_CODES:
            digits.append(str(G_CODES.index(chunk)))
            parity += "G"
        else:
            return None
    if parity not in PARITY:
        return None
    for i in range(6):
        chunk = bits[50 + 7 * i: 57 + 7 * i]
        if chunk not in R_CODES:
            return None
        digits.append(str(R_CODES.index(chunk)))
    code = str(PARITY.index(parity)) + "".join(digits)
    return code if ean13_valid(code) else None


def render_l0(fields: list[str], barcode: str | None, size: tuple[int, int] = (600, 420), seed_colour: tuple[int, int, int] = (250, 250, 245)) -> Image.Image:
    """Rasterise a synthetic L0 label (text lines + optional EAN-13). Used for fixtures and the end-card renderer."""

    image = Image.new("RGB", size, seed_colour)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=34)
    y = 14
    for line in fields:
        draw.text((20, y), line, fill=(10, 10, 10), font=font)
        y += 48
    if barcode:
        bars = render_ean13(barcode, module_px=3, height=max(40, size[1] - y - 20))
        image.paste(bars, (max(0, (size[0] - bars.width) // 2), min(y, size[1] - bars.height - 8)))
    return image


# --------------------------------------------------------------------------- perspective compositing
Quad = list[tuple[float, float]]  # tl, tr, br, bl


def quad_from_roi(roi: tuple[int, int, int, int]) -> Quad:
    x, y, w, h = roi
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def quad_valid(quad: Quad) -> bool:
    """Convex and not flipped (clockwise in image coordinates)."""

    if len(quad) != 4:
        return False
    signs = []
    for i in range(4):
        (x1, y1), (x2, y2), (x3, y3) = quad[i], quad[(i + 1) % 4], quad[(i + 2) % 4]
        signs.append((x2 - x1) * (y3 - y2) - (y2 - y1) * (x3 - x2))
    return all(s > 0 for s in signs)


def _solve(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    n = len(rhs)
    a = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            raise StudioError("DEGENERATE_QUAD", "The label quad is degenerate.", 422)
        a[col], a[pivot] = a[pivot], a[col]
        for r in range(n):
            if r != col:
                factor = a[r][col] / a[col][col]
                a[r] = [x - factor * y for x, y in zip(a[r], a[col], strict=True)]
    return [a[i][n] / a[i][i] for i in range(n)]


def _coeffs(quad: Quad, src: tuple[int, int]) -> list[float]:
    """Pillow PERSPECTIVE coefficients mapping output (quad) coordinates back to the source rectangle."""

    w, h = src
    source = [(0, 0), (w, 0), (w, h), (0, h)]
    rows, rhs = [], []
    for (x, y), (u, v) in zip(quad, source, strict=True):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rhs.append(u)
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        rhs.append(v)
    return _solve(rows, rhs)


def warp_label(l0: Image.Image, quad: Quad, canvas: tuple[int, int]) -> Image.Image:
    """RGBA canvas with the L0 artwork fitted to `quad` (homography), transparent elsewhere."""

    if not quad_valid(quad):
        raise StudioError("QUAD_INVALID", "Label quad must be a convex, unflipped quadrilateral.", 422)
    coeffs = _coeffs(quad, l0.size)
    rgb = l0.convert("RGB").transform(canvas, Image.Transform.PERSPECTIVE, coeffs, Image.Resampling.BICUBIC)
    mask = Image.new("L", l0.size, 255).transform(canvas, Image.Transform.PERSPECTIVE, coeffs, Image.Resampling.BILINEAR)
    out = rgb.convert("RGBA")
    out.putalpha(mask)
    return out


def composite_frame(frame: Image.Image, overlay: Image.Image) -> Image.Image:
    base = frame.convert("RGBA")
    base.alpha_composite(overlay)
    return base.convert("RGB")


# --------------------------------------------------------------------------- OCR
class OcrEngine(Protocol):
    name: str

    def read(self, image: Image.Image) -> str: ...


class TesseractCli:
    name = "tesseract-cli"

    def __init__(self, binary: str, langs: str = "eng") -> None:
        self.binary, self.langs = binary, langs

    def read(self, image: Image.Image) -> str:
        buf = io.BytesIO()
        image.convert("RGB").save(buf, "PNG")
        done = subprocess.run([self.binary, "stdin", "stdout", "-l", self.langs, "--psm", "6"], input=buf.getvalue(), capture_output=True, timeout=60, check=False)
        if done.returncode != 0:
            raise StudioError("OCR_FAILED", "tesseract failed.", 502)
        return done.stdout.decode("utf-8", errors="replace")


OVERRIDES: dict[str, OcrEngine] = {}


def get_ocr_engine() -> OcrEngine | None:
    if "default" in OVERRIDES:
        return OVERRIDES["default"]
    binary = shutil.which(os.environ.get("STUDIO_OCR_COMMAND", "tesseract"))
    return TesseractCli(binary, os.environ.get("STUDIO_OCR_LANGS", "eng")) if binary else None


def normalise(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def match_fields(text: str, fields: list[str]) -> dict[str, Any]:
    haystack = normalise(text)
    missing = [f for f in fields if normalise(f) not in haystack]
    return {"total": len(fields), "matched": len(fields) - len(missing), "missing": missing}


def verify_label(region: Image.Image, expected: Image.Image, manifest: dict[str, Any], engine: OcrEngine | None) -> dict[str, Any]:
    """OCR key fields (100 %), barcode must decode to the manifest value, SSIM against the expected rendering."""

    from app.studio.media import vision

    fields = [str(x) for x in manifest.get("fields", [])]
    barcode = manifest.get("barcode")
    result: dict[str, Any] = {"ssim": round(vision.ssim(region, expected.resize(region.size)), 4)}
    if fields:
        if engine is None:
            result["ocr"] = {"status": "NOT_RUN", "reason": "NO_OCR_ENGINE"}
        else:
            text = engine.read(region)
            result["ocr"] = {"status": "RUN", "engine": engine.name, **match_fields(text, fields)}
    if barcode:
        decoded = decode_ean13(region)
        result["barcode"] = {"expected": barcode, "decoded": decoded, "ok": decoded == barcode}
    return result
