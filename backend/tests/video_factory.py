"""Synthetic MP4s for tests. Not a gameplay recording."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def write_test_video(
    path: Path,
    *,
    duration: float = 4.0,
    fps: int = 10,
    size: str = "320x180",
    metadata: dict[str, str] | None = None,
) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is not installed")
    path.parent.mkdir(parents=True, exist_ok=True)
    font = _font()
    video_filter = None
    if font is not None:
        video_filter = (
            f"drawtext=fontfile={font}:text='%{{pts\\:hms}}':fontsize=18:"
            "fontcolor=white:box=1:boxcolor=black@0.5:x=8:y=8"
        )
    command = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size={size}:rate={fps}:duration={duration}",
    ]
    if video_filter:
        command += ["-vf", video_filter]
    for key, value in (metadata or {}).items():
        command += ["-metadata", f"{key}={value}"]
    command += ["-pix_fmt", "yuv420p", str(path)]
    subprocess.run(command, check=True, capture_output=True, text=True)
    return path


def _font() -> Path | None:
    candidates = [
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
        Path("/usr/share/fonts/truetype/freefont/FreeSans.ttf"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None
