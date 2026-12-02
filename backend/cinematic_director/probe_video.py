"""Read duration, frame rate, and size with ffprobe.

format.tags are kept as the file stored them. They are not turned into a time
mapping. No ReplayMod render-metadata keys are assumed.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from cinematic_director.errors import UserFacingError

RENDER_METADATA_NOTE = (
    "ReplayMod가 렌더 영상에 남기는 시간 정보 형식은 확인된 것이 없습니다. "
    "그래서 format.tags 는 해석하지 않고 그대로 둡니다. 시간 맞추기는 기본값(시작 차이 0, 배속 1)에서 시작합니다."
)


def probe_file(ffprobe: str, path: Path) -> dict[str, Any]:
    command = [
        ffprobe,
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(path),
    ]
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UserFacingError("ffprobe 를 실행하지 못했습니다. FFmpeg 설치를 확인해 주세요.") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else "출력 없음"
        raise UserFacingError(f"영상 정보를 읽지 못했습니다. {tail}")
    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise UserFacingError("ffprobe 응답이 JSON이 아닙니다.") from exc
    streams = payload.get("streams") or []
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    if not isinstance(video, dict):
        raise UserFacingError("이 파일에서 영상 스트림을 찾지 못했습니다. MP4인지 확인해 주세요.")
    fmt = payload.get("format") if isinstance(payload.get("format"), dict) else {}
    duration = _duration_seconds(video, fmt)
    if duration is None or duration <= 0:
        raise UserFacingError("영상 길이를 읽지 못했습니다. 길이가 없는 파일은 프레임을 뽑을 수 없습니다.")
    fps, fps_source = _fps(video)
    width = _int_or_none(video.get("width"))
    height = _int_or_none(video.get("height"))
    if not width or not height:
        raise UserFacingError("영상 가로와 세로를 읽지 못했습니다.")
    tags = fmt.get("tags") if isinstance(fmt.get("tags"), dict) else {}
    return {
        "durationSec": round(duration, 6),
        "durationMs": int(round(duration * 1000)),
        "fps": None if fps is None else round(fps, 6),
        "fpsSource": fps_source,
        "width": width,
        "height": height,
        "codec": video.get("codec_name") or None,
        "formatName": fmt.get("format_name") or None,
        "formatTags": {str(key): str(value) for key, value in tags.items()},
        "renderMetadata": None,
        "renderMetadataNote": RENDER_METADATA_NOTE,
    }


def _duration_seconds(video: dict[str, Any], fmt: dict[str, Any]) -> float | None:
    for raw in (fmt.get("duration"), video.get("duration")):
        if raw in (None, "", "N/A"):
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return None


def _fps(video: dict[str, Any]) -> tuple[float | None, str | None]:
    for key in ("avg_frame_rate", "r_frame_rate"):
        parsed = _rate(video.get(key))
        if parsed and parsed > 0:
            return parsed, key
    return None, None


def _rate(raw: Any) -> float | None:
    if raw in (None, "", "0/0", "N/A"):
        return None
    text = str(raw)
    if "/" in text:
        num, den = text.split("/", 1)
        try:
            den_value = float(den)
            if den_value == 0:
                return None
            return float(num) / den_value
        except ValueError:
            return None
    try:
        return float(text)
    except ValueError:
        return None


def _int_or_none(raw: Any) -> int | None:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None
