"""Controlled vocabularies, hashing and file sniffing shared by the Studio domain."""

from __future__ import annotations

import hashlib
import json
import re
import struct
import uuid
from datetime import datetime, timezone
from typing import Any

ROLES = ("OWNER", "EDITOR", "REVIEWER", "VIEWER", "SYSTEM")
HUMAN_ROLES = ("OWNER", "EDITOR", "REVIEWER", "VIEWER")
MEMBER_STATUSES = ("ACTIVE", "DISABLED")

ASSET_TYPES = (
    "PERSONA_MASTER",
    "CHARACTER_SHEET",
    "EXTRA_ANGLE",
    "BACKGROUND",
    "POPULATED_SCENE",
    "ANCHOR_MAP",
    "PRODUCT_VISUAL",
    "BRAND_ASSET",
    "REFERENCE_UPLOAD",
)
ASSET_PREFIX = {
    "PERSONA_MASTER": "PM",
    "CHARACTER_SHEET": "CS",
    "EXTRA_ANGLE": "XA",
    "BACKGROUND": "BG",
    "POPULATED_SCENE": "PS",
    "ANCHOR_MAP": "AM",
    "PRODUCT_VISUAL": "PV",
    "BRAND_ASSET": "BA",
    "REFERENCE_UPLOAD": "RU",
}
SCENE_OCCUPANCIES = ("EMPTY", "POPULATED", "UNSPECIFIED")
MATERIAL_STATES = ("EXTRUDED", "SPREAD", "THIN_LAYER")
SOURCE_FACT_GRADES = ("L0_OFFICIAL", "VERIFIED_SOURCE", "DECLARED", "INFERRED", "UNKNOWN")
BIBLE_TYPES = (
    "CHARACTER",
    "BACKGROUND",
    "PRODUCT_VISUAL",
    "WARDROBE",
    "AUDIENCE",
    "STYLE",
)
VERSION_STATUSES = (
    "DRAFT",
    "INGESTING",
    "VALIDATING",
    "READY_FOR_APPROVAL",
    "QUARANTINED",
    "VALIDATED",
    "APPROVED",
    "LOCKED",
    "REFERENCED_BY_SHOT",
    "SUPERSEDED",
    "REJECTED",
)
RIGHTS_STATUSES = ("UNKNOWN", "PENDING", "CLEARED", "RESTRICTED", "EXPIRED")
GATES = ("G1", "G2", "G3", "G4", "RIGHTS", "PRODUCT_FACT", "CLAIM", "ASSET_LOCK")
REVIEW_DECISIONS = ("APPROVED", "REJECTED", "CHANGES_REQUESTED")
REUSE_RESULTS = (
    "REUSE_FULL",
    "REUSE_PARTIAL",
    "REJECT_INCOMPATIBLE",
    "ASK_USER",
)
PROMPT_REVIEW_POLICIES = (
    "REVIEW_REQUIRED",
    "AUTO_REVIEW",
    "POLICY_AUTO_APPROVE",
)
WORK_ORDER_OPERATIONS = (
    "CREATE",
    "UPDATE",
    "CREATE_OR_COMPLETE",
    "ADD_PANELS",
    "REGENERATE_SELECTED_PANELS",
)
WORK_ORDER_STATUSES = (
    "REQUESTED",
    "REUSE_CHECK",
    "COMPATIBILITY_CHECK",
    "PROMPT_DRAFT",
    "PROMPT_REVIEW",
    "GENERATION_QUEUED",
    "GENERATING",
    "INGESTING",
    "VALIDATING",
    "READY_FOR_APPROVAL",
    "APPROVED",
    "LOCKED",
    "REFERENCED_BY_SHOT",
    "SUPERSEDED",
    "FAILED",
    "CANCELLED",
)
# Default hard cap for one video-generation campaign, in fen (CNY 160).
DEFAULT_CAMPAIGN_BUDGET_FEN = 16_000

ALLOWED_UPLOAD_MIME = {"image/png", "image/jpeg", "image/webp"}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_PIXELS = 64_000_000

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def new_id() -> str:
    return str(uuid.uuid4())


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def hash_json(value: Any) -> str:
    return sha256_bytes(canonical_json(value).encode("utf-8"))


def safe_filename(name: str) -> str:
    cleaned = _SAFE_NAME.sub("_", name.strip().split("/")[-1].split("\\")[-1]).strip("._")
    return (cleaned or "file")[:120]


class FileValidationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def sniff_image(data: bytes) -> dict[str, Any]:
    """Identify an image from its bytes (never the client MIME) and read its geometry."""

    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        width, height = struct.unpack(">II", data[16:24])
        color_type = data[25]
        return {
            "mime": "image/png",
            "width": width,
            "height": height,
            "alpha": color_type in (4, 6) or b"tRNS" in data[:4096],
        }
    if data[:3] == b"\xff\xd8\xff":
        index = 2
        while index + 9 < len(data):
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            length = struct.unpack(">H", data[index + 2 : index + 4])[0]
            if marker in range(0xC0, 0xD0) and marker not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack(">HH", data[index + 5 : index + 9])
                return {"mime": "image/jpeg", "width": width, "height": height, "alpha": False}
            index += 2 + length
        raise FileValidationError("IMAGE_DECODE_FAILED", "JPEG has no frame header.")
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8 " and len(data) >= 30:
            width, height = struct.unpack("<HH", data[26:30])
            return {"mime": "image/webp", "width": width & 0x3FFF, "height": height & 0x3FFF, "alpha": False}
        if chunk == b"VP8L" and len(data) >= 25:
            bits = struct.unpack("<I", data[21:25])[0]
            return {"mime": "image/webp", "width": (bits & 0x3FFF) + 1, "height": ((bits >> 14) & 0x3FFF) + 1, "alpha": True}
        if chunk == b"VP8X" and len(data) >= 30:
            width = int.from_bytes(data[24:27], "little") + 1
            height = int.from_bytes(data[27:30], "little") + 1
            return {"mime": "image/webp", "width": width, "height": height, "alpha": bool(data[20] & 0x10)}
    raise FileValidationError("UNSUPPORTED_FILE_TYPE", "File content is not a supported image.")


def validate_image_upload(data: bytes, declared_mime: str) -> dict[str, Any]:
    if not data:
        raise FileValidationError("EMPTY_FILE", "Uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise FileValidationError("FILE_TOO_LARGE", "Uploaded file exceeds the size limit.")
    info = sniff_image(data)
    if info["mime"] != declared_mime:
        raise FileValidationError("MIME_MISMATCH", "Declared MIME does not match file content.")
    if info["width"] <= 0 or info["height"] <= 0 or info["width"] * info["height"] > MAX_PIXELS:
        raise FileValidationError("PIXEL_LIMIT", "Image dimensions are outside the allowed range.")
    return info
