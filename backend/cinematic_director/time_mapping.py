"""Video time to replay time. This mapping is ours. It is not ReplayMod metadata.

The MP4 is a file the user rendered. Nothing verified in Phase 0 says the picture
starts at replay time 0 or plays at 1x, and ReplayMod does not have a render-metadata
format this program is allowed to invent. The default is offset 0 and speed 1.
The user can change it.

    replay_time_ms = round(video_time_ms * speed + offset_ms)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cinematic_director.errors import UserFacingError

MAPPING_FORMAT = "ai-cinematic-director.time-mapping"
MAPPING_VERSION = 1
FORMULA = "replay_time_ms = round(video_time_ms * speed + offset_ms)"
MAPPING_NOTE = (
    "이 값은 사용자가 맞춘 영상 시각과 리플레이 시각의 대응입니다. "
    "ReplayMod 렌더 메타데이터가 아닙니다. "
    "영상이 리플레이 0초에서 시작하거나 1배속이라고 가정하지 않습니다. "
    "기본값은 시작 차이 0, 배속 1입니다."
)

MIN_SPEED = 0.05
MAX_SPEED = 20.0
MAX_ABS_OFFSET_MS = 86_400_000.0


def default_mapping(*, replay_id: str | None = None) -> dict[str, Any]:
    return _document(0.0, 1.0, "default", [], replay_id)


def replay_time_ms(video_time_ms: float, offset_ms: float, speed: float) -> int:
    return int(round(float(video_time_ms) * float(speed) + float(offset_ms)))


def video_time_ms(replay_time_ms: float, offset_ms: float, speed: float) -> float:
    speed_value = float(speed)
    if speed_value == 0:
        raise UserFacingError("배속이 0이면 영상 시각으로 되돌릴 수 없습니다.")
    return (float(replay_time_ms) - float(offset_ms)) / speed_value


def mapping_from_request(
    *,
    offset_ms: float | None,
    speed: float | None,
    points: list[dict[str, Any]] | None,
    reset: bool,
    replay_id: str | None,
) -> dict[str, Any]:
    if reset:
        return default_mapping(replay_id=replay_id)
    cleaned = [_point(item) for item in (points or [])]
    if len(cleaned) >= 2:
        offset, rate, method = _from_two_points(cleaned[0], cleaned[1])
        stored = cleaned[:2]
    elif len(cleaned) == 1:
        rate = 1.0 if speed is None else float(speed)
        offset = float(cleaned[0]["replayMs"]) - float(cleaned[0]["videoMs"]) * rate
        method = "offset"
        stored = cleaned
    else:
        if offset_ms is None or speed is None:
            raise UserFacingError("시작 차이와 배속을 입력하거나, 맞출 화면을 지정해 주세요.")
        offset = float(offset_ms)
        rate = float(speed)
        method = "default" if offset == 0 and rate == 1 else "manual"
        stored = []
    _check_range(offset, rate)
    return _document(offset, rate, method, stored, replay_id)


def _from_two_points(first: dict[str, Any], second: dict[str, Any]) -> tuple[float, float, str]:
    video_span = float(second["videoMs"]) - float(first["videoMs"])
    if abs(video_span) < 1:
        raise UserFacingError("두 점의 영상 시각이 같습니다. 다른 순간을 골라 주세요.")
    rate = (float(second["replayMs"]) - float(first["replayMs"])) / video_span
    if rate <= 0:
        raise UserFacingError(
            "두 점을 이으면 시간이 거꾸로 흐릅니다. 나중 화면이 더 늦은 리플레이 시각이 되게 골라 주세요."
        )
    offset = float(first["replayMs"]) - float(first["videoMs"]) * rate
    return offset, rate, "two_point"


def _point(raw: dict[str, Any]) -> dict[str, float]:
    try:
        video = float(raw["video_ms"] if "video_ms" in raw else raw["videoMs"])
        replay = float(raw["replay_ms"] if "replay_ms" in raw else raw["replayMs"])
    except (KeyError, TypeError, ValueError) as exc:
        raise UserFacingError("맞출 점에는 영상 시각과 리플레이 시각이 모두 필요합니다.") from exc
    return {"videoMs": video, "replayMs": replay}


def _check_range(offset_ms: float, speed: float) -> None:
    if not (MIN_SPEED <= speed <= MAX_SPEED):
        raise UserFacingError(
            f"배속은 {MIN_SPEED:g}배에서 {MAX_SPEED:g}배 사이로 해 주세요. 지금 값은 {speed:g}배입니다."
        )
    if abs(offset_ms) > MAX_ABS_OFFSET_MS:
        raise UserFacingError("시작 차이가 하루를 넘습니다. 밀리초를 다시 확인해 주세요.")


def _document(
    offset_ms: float,
    speed: float,
    method: str,
    points: list[dict[str, float]],
    replay_id: str | None,
) -> dict[str, Any]:
    return {
        "format": MAPPING_FORMAT,
        "formatVersion": MAPPING_VERSION,
        "notReplayModFormat": True,
        "note": MAPPING_NOTE,
        "formula": FORMULA,
        "offsetMs": round(float(offset_ms), 3),
        "speed": round(float(speed), 6),
        "method": method,
        "points": points,
        "replayId": replay_id,
    }


def write_mapping_file(path: Path, mapping: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
