"""Bounded base64 data-URL encoding for oversized local reference images."""

from __future__ import annotations

import base64
from pathlib import Path
import subprocess

_DESCENDING_EDGES = (1536, 1280, 1024, 768, 512, 256)
_PNG_PREFIX = "data:image/png;base64,"


class ReferenceImageEncodingError(RuntimeError):
    """Raised when a local reference image cannot be downscaled within the byte cap."""


def _data_url_length(raw_bytes: bytes) -> int:
    return len(_PNG_PREFIX) + 4 * ((len(raw_bytes) + 2) // 3)


def bounded_reference_image_data_url(
    path: Path,
    *,
    max_bytes: int,
    ffmpeg_path: str = "ffmpeg",
) -> str:
    """Downscale a local reference image into a PNG data URL fitting within max_bytes.

    Never modifies the original file on disk.
    """

    if not path.is_file():
        raise ReferenceImageEncodingError(f"Reference image does not exist: {path}")
    if max_bytes <= len(_PNG_PREFIX):
        raise ReferenceImageEncodingError("Reference image byte cap is too small.")

    last_error: str | None = None
    for max_edge in _DESCENDING_EDGES:
        scale_filter = (
            f"scale='min({max_edge},iw)':'min({max_edge},ih)':force_original_aspect_ratio=decrease"
        )
        cmd = [
            ffmpeg_path,
            "-v",
            "error",
            "-threads",
            "1",
            "-i",
            str(path),
            "-vf",
            scale_filter,
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "pipe:1",
        ]
        try:
            completed = subprocess.run(
                cmd,
                capture_output=True,
                check=False,
                timeout=30,
            )
        except OSError as exc:
            raise ReferenceImageEncodingError(
                f"FFmpeg could not be executed to downscale reference image: {exc}"
            ) from exc
        if completed.returncode != 0 or not completed.stdout:
            last_error = completed.stderr.decode("utf-8", errors="replace").strip()
            continue
        png_bytes = completed.stdout
        if _data_url_length(png_bytes) <= max_bytes:
            return _PNG_PREFIX + base64.b64encode(png_bytes).decode("ascii")

    detail = f" ({last_error})" if last_error else ""
    raise ReferenceImageEncodingError(
        f"Reference image {path.name} could not fit within {max_bytes} bytes{detail}."
    )
