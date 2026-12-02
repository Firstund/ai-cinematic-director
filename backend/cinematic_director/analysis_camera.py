"""Follow camera for an analysis render, written as ReplayMod timelines.json.

The JSON shape is the one ReplayMod writes and the skill
replay-cinematic-director verified in-game on 2026-11-30
(``scripts/rmc/mcpr.py`` ``build_follow_timeline`` / ``validate_timelines``,
sample ``samples/real/timelines.right6s_verified.json``).

Camera math matches that skill: body focus 0.72 blocks above the feet,
stored camera y is the eye minus 1.62, yaw is ``atan2(-(focus_x - eye_x), focus_z - eye_z)``,
and a positive pitch looks down. Height here is blocks above the feet.
The skill's verified path used height 0. A raised camera is the same formula
with a height term, which that skill also uses when it writes timelines
(``scripts/rmc/replay_plan.py`` ``_pose``).

This file does not invent timeline fields. ``validate_timelines`` is the skill's
check, copied so a path is refused before it is written.
"""

from __future__ import annotations

import json
import math
from typing import Any

from cinematic_director.errors import UserFacingError

# Skill constants (rmc/mcpr.py). Do not retune them.
FOCUS_HEIGHT = 1.8 * 0.5 * 0.8
CAMERA_EYE = 1.62

DEFAULT_DISTANCE = 5.0
DEFAULT_HEIGHT = 2.5
DEFAULT_INTERVAL_MS = 1000
GAP_MS = 2000
TELEPORT_BLOCKS = 24.0
TELEPORT_BLOCKS_PER_SEC = 30.0

OCCLUSION_NOTE = (
    "카메라가 플레이어에게서 멀어지면 사이의 블록에 가려질 수 있습니다. "
    "블록은 검사하지 않습니다. 기본 거리 5칸, 높이 2.5칸은 가깝게 둔 값입니다. "
    "14칸까지 물러난 시험에서는 실제로 가려졌습니다."
)


def normalize_options(distance: float | None, height: float | None, interval_ms: int | None) -> dict[str, Any]:
    dist = DEFAULT_DISTANCE if distance is None else float(distance)
    high = DEFAULT_HEIGHT if height is None else float(height)
    interval = DEFAULT_INTERVAL_MS if interval_ms is None else int(interval_ms)
    if not math.isfinite(dist) or not 2 <= dist <= 16:
        raise UserFacingError("거리는 2칸에서 16칸 사이로 해 주세요. 기본은 5칸입니다.")
    if not math.isfinite(high) or not 0 <= high <= 8:
        raise UserFacingError("높이는 0칸에서 8칸 사이로 해 주세요. 기본은 2.5칸입니다.")
    if interval < 200 or interval > 5000:
        raise UserFacingError("키프레임 간격은 0.2초에서 5초 사이로 해 주세요. 기본은 1초입니다.")
    return {"distance": dist, "height": high, "intervalMs": interval}


def build_analysis_timeline(
    samples: list[dict[str, Any]],
    *,
    duration_ms: int,
    distance: float,
    height: float,
    interval_ms: int,
    death_times_ms: list[int] | None = None,
) -> dict[str, Any]:
    """Return the ``{"": [time path, camera path]}`` object. Not the whole file if other keys exist."""
    if not isinstance(duration_ms, int) or isinstance(duration_ms, bool) or duration_ms <= 0:
        raise UserFacingError("리플레이 길이를 모르면 분석용 경로를 만들 수 없습니다.")
    points = _samples(samples, duration_ms)
    if len(points) < 1:
        raise UserFacingError("녹화한 사람의 재생 중 위치가 없습니다. 먼저 추출을 해 주세요.")
    runs = _split_runs(points, death_times_ms or [])
    keyframes = _camera_keyframes(runs, duration_ms, distance, height, interval_ms)
    timeline = {
        "": [
            _time_path(duration_ms),
            {
                "keyframes": keyframes,
                "segments": [0] * (len(keyframes) - 1),
                "interpolators": [
                    {
                        "type": {"type": "catmull-rom-spline", "alpha": 0.5},
                        "properties": ["camera:rotation", "camera:position"],
                    }
                ],
            },
        ]
    }
    errors = validate_timelines(timeline)
    if errors:
        raise UserFacingError("만든 카메라 경로가 ReplayMod 형식 검사를 통과하지 못했습니다.")
    return timeline


def timeline_summary(timeline: dict[str, Any], *, cuts: int) -> dict[str, Any]:
    camera = timeline[""][1]["keyframes"]
    return {
        "cameraKeyframes": len(camera),
        "cuts": cuts,
        "durationMs": timeline[""][0]["keyframes"][-1]["time"],
        "timeMapping": {"offsetMs": 0, "speed": 1, "method": "default"},
        "occlusionNote": OCCLUSION_NOTE,
    }


def count_cuts(samples: list[dict[str, Any]], death_times_ms: list[int] | None, duration_ms: int) -> int:
    points = _samples(samples, duration_ms)
    if not points:
        return 0
    return max(0, len(_split_runs(points, death_times_ms or [])) - 1)


def validate_timelines(obj: Any) -> list[str]:
    """Same checks as replay-cinematic-director ``rmc.mcpr.validate_timelines``."""
    errs: list[str] = []
    if not isinstance(obj, dict):
        return ["timelines.json 최상위는 객체여야 합니다."]
    paths = obj.get("")
    if not isinstance(paths, list) or len(paths) != 2:
        return ['"" 타임라인은 경로 2개(시간, 카메라)의 목록이어야 합니다.']
    for idx, path in enumerate(paths):
        if not isinstance(path, dict) or set(path) != {"keyframes", "segments", "interpolators"}:
            errs.append(f"경로 {idx}: 키는 keyframes/segments/interpolators 만 있어야 합니다.")
            return errs
        frames = path["keyframes"]
        if not isinstance(frames, list) or len(frames) < 2:
            errs.append(f"경로 {idx}: 키프레임이 2개 이상이어야 합니다.")
            return errs
        times = [frame.get("time") if isinstance(frame, dict) else None for frame in frames]
        if not all(isinstance(item, int) and not isinstance(item, bool) for item in times):
            errs.append(f"경로 {idx}: time 은 정수(ms)여야 합니다.")
        elif times[0] != 0 or any(later <= earlier for earlier, later in zip(times, times[1:])):
            errs.append(f"경로 {idx}: time 은 0 에서 시작해 계속 커져야 합니다.")
        if path["segments"] != [0] * (len(frames) - 1):
            errs.append(f"경로 {idx}: segments 는 0 이 (키프레임 수 - 1) 개여야 합니다.")
        for frame in frames:
            if not isinstance(frame, dict) or set(frame) != {"time", "properties"}:
                errs.append(f"경로 {idx}: 키프레임 키는 time/properties 만.")
                break
    if errs:
        return errs
    time_path, camera_path = paths
    for frame in time_path["keyframes"]:
        props = frame["properties"]
        if set(props) != {"timestamp"} or not isinstance(props["timestamp"], int) or isinstance(props["timestamp"], bool) or props["timestamp"] < 0:
            errs.append("시간 경로: properties 는 {timestamp: 0 이상 정수} 만.")
            break
    if time_path["interpolators"] != [{"type": "linear", "properties": ["timestamp"]}]:
        errs.append("시간 경로: interpolators 는 linear/timestamp 여야 합니다.")
    for frame in camera_path["keyframes"]:
        props = frame["properties"]
        if set(props) != {"camera:rotation", "camera:position"}:
            errs.append("카메라 경로: properties 는 camera:rotation, camera:position 만.")
            break
        for key in ("camera:rotation", "camera:position"):
            value = props[key]
            if not (isinstance(value, list) and len(value) == 3 and all(_num(item) for item in value)):
                errs.append(f"카메라 경로: {key} 는 숫자 3개여야 합니다.")
                break
    if camera_path["interpolators"] != [
        {"type": {"type": "catmull-rom-spline", "alpha": 0.5}, "properties": ["camera:rotation", "camera:position"]}
    ]:
        errs.append("카메라 경로: interpolators 는 catmull-rom-spline(alpha 0.5) 여야 합니다.")
    if time_path["keyframes"][-1]["time"] != camera_path["keyframes"][-1]["time"]:
        errs.append("시간 경로와 카메라 경로의 끝 시각이 다릅니다.")
    return errs


def dumps_timelines(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _samples(raw: list[dict[str, Any]], duration_ms: int) -> list[dict[str, float]]:
    points = []
    for item in raw:
        try:
            moment = int(item["t"])
        except (KeyError, TypeError, ValueError):
            continue
        if moment <= 0 or moment > duration_ms:
            continue
        yaw = item.get("headYaw")
        if yaw is None:
            yaw = item.get("yaw")
        if yaw is None:
            continue
        try:
            points.append(
                {
                    "t": moment,
                    "x": float(item["x"]),
                    "y": float(item["y"]),
                    "z": float(item["z"]),
                    "yaw": float(yaw),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    points.sort(key=lambda item: item["t"])
    return points


def _split_runs(points: list[dict[str, float]], deaths: list[int]) -> list[list[dict[str, float]]]:
    death_times = sorted(int(item) for item in deaths)
    runs: list[list[dict[str, float]]] = [[points[0]]]
    for previous, current in zip(points, points[1:]):
        if _cut(previous, current, death_times):
            runs.append([current])
        else:
            runs[-1].append(current)
    return runs


def _cut(previous: dict[str, float], current: dict[str, float], deaths: list[int]) -> bool:
    dt = int(current["t"] - previous["t"])
    if dt > GAP_MS:
        return True
    if any(int(previous["t"]) < death <= int(current["t"]) for death in deaths):
        return True
    dist = math.dist(
        (previous["x"], previous["y"], previous["z"]),
        (current["x"], current["y"], current["z"]),
    )
    if dist >= TELEPORT_BLOCKS:
        return True
    if dt > 0 and dist / (dt / 1000) >= TELEPORT_BLOCKS_PER_SEC:
        return True
    return False


def _camera_keyframes(
    runs: list[list[dict[str, float]]],
    duration_ms: int,
    distance: float,
    height: float,
    interval_ms: int,
) -> list[dict[str, Any]]:
    pieces: list[tuple[int, dict[str, float]]] = []
    first = _interp(runs[0], int(runs[0][0]["t"]))
    pieces.append((0, first))
    for index, run in enumerate(runs):
        states = [_interp(run, moment) for moment in _run_times(run, interval_ms)]
        states = _smooth(states)
        for state in states:
            _add(pieces, int(state["t"]), state)
        if index + 1 >= len(runs):
            continue
        hold = dict(pieces[-1][1])
        nxt = int(runs[index + 1][0]["t"])
        jump = max(pieces[-1][0] + 1, nxt - 1)
        if jump < nxt:
            held = dict(hold)
            held["t"] = jump
            _add(pieces, jump, held)
    if pieces[-1][0] < duration_ms:
        held = dict(pieces[-1][1])
        held["t"] = duration_ms
        _add(pieces, duration_ms, held)
    pieces = [(moment, state) for moment, state in pieces if moment <= duration_ms]
    if pieces[-1][0] != duration_ms:
        held = dict(pieces[-1][1])
        held["t"] = duration_ms
        pieces.append((duration_ms, held))
    frames = []
    previous_yaw: float | None = None
    for moment, state in pieces:
        rotation, position = _pose(state, distance, height, previous_yaw)
        previous_yaw = rotation[0]
        frames.append(
            {
                "time": moment,
                "properties": {"camera:rotation": rotation, "camera:position": position},
            }
        )
    return frames


def _run_times(run: list[dict[str, float]], interval_ms: int) -> list[int]:
    start = int(run[0]["t"])
    end = int(run[-1]["t"])
    times = [start]
    cursor = start + interval_ms
    while cursor < end:
        times.append(cursor)
        cursor += interval_ms
    if times[-1] != end:
        times.append(end)
    return times


def _add(pieces: list[tuple[int, dict[str, float]]], moment: int, state: dict[str, float]) -> None:
    if pieces and moment < pieces[-1][0]:
        return
    if pieces and moment == pieces[-1][0]:
        pieces[-1] = (moment, state)
        return
    pieces.append((moment, state))


def _interp(run: list[dict[str, float]], moment: int) -> dict[str, float]:
    if moment <= int(run[0]["t"]):
        state = dict(run[0])
        state["t"] = moment
        return state
    if moment >= int(run[-1]["t"]):
        state = dict(run[-1])
        state["t"] = moment
        return state
    for previous, current in zip(run, run[1:]):
        if int(previous["t"]) <= moment <= int(current["t"]):
            span = int(current["t"]) - int(previous["t"])
            blend = 0 if span == 0 else (moment - int(previous["t"])) / span
            yaw = _unwrap(float(current["yaw"]), float(previous["yaw"]))
            return {
                "t": moment,
                "x": previous["x"] + (current["x"] - previous["x"]) * blend,
                "y": previous["y"] + (current["y"] - previous["y"]) * blend,
                "z": previous["z"] + (current["z"] - previous["z"]) * blend,
                "yaw": previous["yaw"] + (yaw - previous["yaw"]) * blend,
            }
    state = dict(run[-1])
    state["t"] = moment
    return state


def _smooth(states: list[dict[str, float]]) -> list[dict[str, float]]:
    if len(states) < 3:
        return states
    unwrapped = [float(states[0]["yaw"])]
    for state in states[1:]:
        unwrapped.append(_unwrap(float(state["yaw"]), unwrapped[-1]))
    smoothed = [dict(states[0])]
    for index in range(1, len(states) - 1):
        group = states[index - 1 : index + 2]
        yaws = unwrapped[index - 1 : index + 2]
        smoothed.append(
            {
                "t": states[index]["t"],
                "x": sum(item["x"] for item in group) / 3,
                "y": sum(item["y"] for item in group) / 3,
                "z": sum(item["z"] for item in group) / 3,
                "yaw": sum(yaws) / 3,
            }
        )
    smoothed.append(dict(states[-1]))
    return smoothed


def _pose(
    state: dict[str, float],
    distance: float,
    height: float,
    previous_yaw: float | None,
) -> tuple[list[float], list[float]]:
    ox, oz = _offset_back(float(state["yaw"]))
    focus_y = float(state["y"]) + FOCUS_HEIGHT
    eye_x = float(state["x"]) + ox * distance
    eye_y = float(state["y"]) + height
    eye_z = float(state["z"]) + oz * distance
    yaw = math.degrees(math.atan2(-(float(state["x"]) - eye_x), (float(state["z"]) - eye_z)))
    if previous_yaw is not None:
        yaw = _unwrap(yaw, previous_yaw)
    dy = eye_y - focus_y
    if dy == 0:
        pitch = -0.0
    else:
        pitch = math.degrees(math.atan2(dy, math.hypot(float(state["x"]) - eye_x, float(state["z"]) - eye_z)))
    return [yaw, pitch, 0.0], [eye_x, eye_y - CAMERA_EYE, eye_z]


def _offset_back(yaw_deg: float) -> tuple[float, float]:
    """Skill ``_offset('BACK', yaw)``. Facing is (-sin yaw, cos yaw). Behind is the opposite."""
    angle = math.radians(yaw_deg)
    facing_x, facing_z = -math.sin(angle), math.cos(angle)
    return -facing_x, -facing_z


def _unwrap(angle: float, reference: float) -> float:
    while angle - reference > 180:
        angle -= 360
    while angle - reference < -180:
        angle += 360
    return angle


def _time_path(duration_ms: int) -> dict[str, Any]:
    return {
        "keyframes": [
            {"time": 0, "properties": {"timestamp": 0}},
            {"time": duration_ms, "properties": {"timestamp": duration_ms}},
        ],
        "segments": [0],
        "interpolators": [{"type": "linear", "properties": ["timestamp"]}],
    }


def _num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
