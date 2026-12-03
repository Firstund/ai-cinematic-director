"""Cheap visual-change scores from extracted JPEG frames.

No OpenCV. Frames are scaled to 16x16 with FFmpeg and compared by color
histogram and brightness. Scores are provisional signals, not scene labels.
If FFmpeg cannot be run, the caller falls back to event-only boundaries.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

EDGE = 16
PIXELS = EDGE * EDGE
CHANNELS = 3
BINS = 8
RAW_BYTES = PIXELS * CHANNELS
WIDE_W = 64
WIDE_H = 36
WIDE_BYTES = WIDE_W * WIDE_H * CHANNELS

# A difference of about this size is a noticeable color change on 16x16 samples.
CHANGE_DIFF = 0.28
STATIC_DIFF = 0.05
STATIC_MIN_MS = 8_000
BRIGHTNESS_JUMP = 0.18
MOTION_JUMP = 0.16


def histogram_distance(left: bytes, right: bytes) -> float:
    """Return 0 when the colors match and at most 1 when they do not."""
    if len(left) != len(right) or len(left) % CHANNELS != 0 or not left:
        return 0.0
    pixels = len(left) // CHANNELS
    first = _histogram(left)
    second = _histogram(right)
    total = 0
    for channel in range(CHANNELS):
        base = channel * BINS
        total += sum(abs(first[base + index] - second[base + index]) for index in range(BINS))
    return total / (CHANNELS * 2 * pixels)


def brightness(rgb: bytes) -> float:
    if len(rgb) % CHANNELS != 0 or not rgb:
        return 0.0
    pixels = len(rgb) // CHANNELS
    total = 0.0
    for index in range(0, len(rgb), 3):
        total += 0.2126 * rgb[index] + 0.7152 * rgb[index + 1] + 0.0722 * rgb[index + 2]
    return total / pixels / 255.0


def motion_magnitude(left: bytes, right: bytes) -> float:
    """Mean absolute pixel change, 0 when the frames match and 1 when every channel flips."""
    if len(left) != len(right) or not left:
        return 0.0
    total = 0
    for before, after in zip(left, right):
        total += abs(before - after)
    return total / len(left) / 255.0


def visual_candidates(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn per-frame differences into boundary candidates on the replay clock."""
    candidates: list[dict[str, Any]] = []
    static_start: int | None = None
    previous_ms: int | None = None
    for sample in samples:
        moment = int(sample["replay_ms"])
        diff = float(sample.get("diff") or 0)
        bright = abs(float(sample.get("brightness_delta") or 0))
        motion = float(sample.get("motion") or 0)
        if diff >= CHANGE_DIFF or bright >= BRIGHTNESS_JUMP or motion >= MOTION_JUMP:
            score = min(1.0, max(diff, bright, motion))
            if motion >= diff and motion >= bright:
                reason = "화면이 크게 움직였습니다."
            elif diff >= bright:
                reason = "화면 색이 갑자기 바뀌었습니다."
            else:
                reason = "화면 밝기가 갑자기 바뀌었습니다."
            candidates.append(
                {
                    "t_ms": moment,
                    "score": round(score, 3),
                    "source": "visual",
                    "kind": None,
                    "hard": False,
                    "reason": reason,
                }
            )
            if static_start is not None and previous_ms is not None and previous_ms - static_start >= STATIC_MIN_MS:
                candidates.append(_static_candidate(static_start))
            static_start = None
        elif diff < STATIC_DIFF and bright < 0.05:
            if static_start is None:
                static_start = moment
        else:
            if static_start is not None and previous_ms is not None and previous_ms - static_start >= STATIC_MIN_MS:
                candidates.append(_static_candidate(static_start))
            static_start = None
        previous_ms = moment
    if static_start is not None and previous_ms is not None and previous_ms - static_start >= STATIC_MIN_MS:
        candidates.append(_static_candidate(previous_ms))
    return candidates


def score_frames(frames: list[dict[str, Any]], ffmpeg: str | None) -> list[dict[str, Any]] | None:
    """Return replay-time samples with diff and brightness_delta, or None if frames cannot be read."""
    return _score(frames, ffmpeg, scale=f"{EDGE}:{EDGE}", frame_bytes=RAW_BYTES, motion=False)


def score_detail(frames: list[dict[str, Any]], ffmpeg: str | None) -> list[dict[str, Any]] | None:
    """64x36 samples with color difference, brightness, and frame-difference motion.

    This is a stronger cheap signal than 16x16, still not a scene understanding.
    """
    return _score(frames, ffmpeg, scale=f"{WIDE_W}:{WIDE_H}", frame_bytes=WIDE_BYTES, motion=True)


def _score(
    frames: list[dict[str, Any]],
    ffmpeg: str | None,
    *,
    scale: str,
    frame_bytes: int,
    motion: bool,
) -> list[dict[str, Any]] | None:
    picked = _stride(frames, 600)
    if len(picked) < 2 or not ffmpeg:
        return None
    raw = _decode(picked, ffmpeg, scale=scale, frame_bytes=frame_bytes)
    if raw is None or len(raw) != len(picked):
        return None
    samples = []
    previous_rgb = raw[0]
    previous_bright = brightness(previous_rgb)
    samples.append({"replay_ms": int(picked[0]["replayTimeMs"]), "diff": 0.0, "brightness_delta": 0.0, "motion": 0.0})
    for frame, rgb in zip(picked[1:], raw[1:]):
        current = brightness(rgb)
        samples.append(
            {
                "replay_ms": int(frame["replayTimeMs"]),
                "diff": round(histogram_distance(previous_rgb, rgb), 4),
                "brightness_delta": round(current - previous_bright, 4),
                "motion": round(motion_magnitude(previous_rgb, rgb), 4) if motion else 0.0,
            }
        )
        previous_rgb = rgb
        previous_bright = current
    return samples


def _static_candidate(moment: int) -> dict[str, Any]:
    return {
        "t_ms": moment,
        "score": 0.55,
        "source": "visual",
        "kind": "rest",
        "hard": False,
        "reason": "화면이 한동안 거의 변하지 않았습니다.",
    }


def _histogram(rgb: bytes) -> list[int]:
    counts = [0] * (CHANNELS * BINS)
    span = 256 // BINS
    for index in range(0, len(rgb), 3):
        for channel in range(CHANNELS):
            bucket = min(BINS - 1, rgb[index + channel] // span)
            counts[channel * BINS + bucket] += 1
    return counts


def _stride(frames: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    ordered = [frame for frame in frames if frame.get("replayTimeMs") is not None and frame.get("path")]
    ordered.sort(key=lambda frame: int(frame["replayTimeMs"]))
    if len(ordered) <= limit:
        return ordered
    step = max(1, len(ordered) // limit)
    return ordered[::step]


def _decode(frames: list[dict[str, Any]], ffmpeg: str, *, scale: str = "16:16", frame_bytes: int = RAW_BYTES) -> list[bytes] | None:
    """Read one RGB sample per frame. A numbered image sequence keeps the count exact."""
    try:
        with tempfile.TemporaryDirectory(prefix="visual-frames-") as folder:
            root = Path(folder)
            for index, frame in enumerate(frames):
                _link_frame(Path(frame["path"]), root / f"f_{index:06d}.jpg")
            completed = subprocess.run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-start_number",
                    "0",
                    "-framerate",
                    "1",
                    "-i",
                    str(root / "f_%06d.jpg"),
                    "-frames:v",
                    str(len(frames)),
                    "-vf",
                    f"scale={scale},format=rgb24",
                    "-f",
                    "rawvideo",
                    "-",
                ],
                check=False,
                capture_output=True,
                timeout=120,
            )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    blob = completed.stdout
    count = len(blob) // frame_bytes
    if count != len(frames):
        return None
    return [blob[index * frame_bytes : (index + 1) * frame_bytes] for index in range(count)]


def _link_frame(source: Path, dest: Path) -> None:
    try:
        os.symlink(source, dest)
    except OSError:
        try:
            os.link(source, dest)
        except OSError:
            shutil.copyfile(source, dest)
