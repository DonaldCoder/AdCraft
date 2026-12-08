"""Thin, deterministic wrappers around ffmpeg/ffprobe used by QA and delivery."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.studio.errors import StudioError


def available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def run(args: Sequence[str], *, timeout: int = 300) -> subprocess.CompletedProcess[bytes]:
    if not available():
        raise StudioError("FFMPEG_UNAVAILABLE", "ffmpeg/ffprobe are not installed on this worker.", 503)
    try:
        return subprocess.run(list(args), capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as error:
        raise StudioError("FFMPEG_TIMEOUT", f"{args[0]} timed out.", 504) from error


def version() -> str:
    out = run(["ffmpeg", "-version"]).stdout.decode(errors="replace").splitlines()
    return out[0] if out else "unknown"


@contextmanager
def tempdir() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="studio-media-") as name:
        yield Path(name)


def probe(path: Path) -> dict[str, Any]:
    done = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)])
    if done.returncode != 0:
        raise StudioError("MEDIA_UNREADABLE", "ffprobe could not read the file.", 422, stderr=done.stderr.decode(errors="replace")[-300:])
    return json.loads(done.stdout)


def summarize(info: dict[str, Any]) -> dict[str, Any]:
    video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    audio = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    duration = float(info.get("format", {}).get("duration") or (video or {}).get("duration") or 0)
    out: dict[str, Any] = {"duration_ms": round(duration * 1000), "has_video": video is not None, "audio_streams": len(audio)}
    if video:
        num, _, den = str(video.get("avg_frame_rate", "0/1")).partition("/")
        out.update(width=int(video["width"]), height=int(video["height"]), codec=video.get("codec_name"), pix_fmt=video.get("pix_fmt"),
                   fps=round(float(num) / float(den or 1), 3) if float(den or 1) else 0.0)
    if audio:
        out["audio_codec"] = audio[0].get("codec_name")
    return out


def extract_frame(path: Path, t_ms: int, *, max_width: int | None = None) -> bytes:
    scale = ["-vf", f"scale={max_width}:-2"] if max_width else []
    done = run(["ffmpeg", "-v", "error", "-ss", f"{t_ms / 1000:.3f}", "-i", str(path), "-frames:v", "1", *scale, "-f", "image2pipe", "-vcodec", "png", "-"])
    if done.returncode != 0 or not done.stdout:
        raise StudioError("FRAME_EXTRACT_FAILED", f"No frame at {t_ms} ms.", 422, stderr=done.stderr.decode(errors="replace")[-300:])
    return done.stdout


def black_and_freeze(path: Path) -> dict[str, float]:
    done = run(["ffmpeg", "-v", "info", "-i", str(path), "-vf", "blackdetect=d=0.1:pic_th=0.98:pix_th=0.10,freezedetect=n=0.001:d=0.5", "-an", "-f", "null", "-"])
    text = done.stderr.decode(errors="replace")
    black = sum(float(x) for x in re.findall(r"black_duration:([0-9.]+)", text))
    freeze = sum(float(x) for x in re.findall(r"freeze_duration: ([0-9.]+)", text))
    return {"black_s": round(black, 3), "freeze_s": round(freeze, 3)}


def audio_peak_db(path: Path) -> float | None:
    done = run(["ffmpeg", "-v", "info", "-i", str(path), "-vn", "-af", "volumedetect", "-f", "null", "-"])
    found = re.search(r"max_volume: (-?[0-9.]+) dB", done.stderr.decode(errors="replace"))
    return float(found.group(1)) if found else None
