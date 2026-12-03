"""Look up the picture and the extracted game data for one replay time.

Positions are the last recorded sample at or before that time. They are not
interpolated. Health packets in this extractor are the recorder's, so a different
lead does not inherit them.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cinematic_director.errors import UserFacingError
from cinematic_director.frame_manifest import read_manifest
from cinematic_director.time_mapping import replay_time_ms, video_time_ms

NEARBY_MS = 1500
EVENT_KINDS = ("health", "death", "hurt_animation", "damage_event", "combat")
KIND_LABEL = {
    "health": "체력",
    "death": "사망",
    "hurt_animation": "피격 애니메이션",
    "damage_event": "피해",
    "combat": "전투 상태",
}


def lookup(
    *,
    video_time_ms_value: float | None,
    replay_time_ms_value: float | None,
    mapping: dict[str, Any],
    probe: dict[str, Any],
    manifest: dict[str, Any] | None,
    extraction_dir: Path | None,
    sections: list[dict[str, Any]],
    players: list[dict[str, Any]],
    recorder: dict[str, Any] | None,
    duration_ms: int | None,
    window_ms: int = NEARBY_MS,
    refined_events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    offset = float(mapping.get("offsetMs") or 0)
    speed = float(mapping.get("speed") or 1)
    if video_time_ms_value is not None and replay_time_ms_value is not None:
        raise UserFacingError("영상 시각과 리플레이 시각 중 하나만 지정해 주세요.")
    if replay_time_ms_value is not None:
        replay_ms = int(round(replay_time_ms_value))
        picture_ms = video_time_ms(replay_ms, offset, speed)
    else:
        picture_ms = 0.0 if video_time_ms_value is None else float(video_time_ms_value)
        replay_ms = replay_time_ms(picture_ms, offset, speed)
    duration = int(probe.get("durationMs") or 0)
    if picture_ms < 0:
        picture_ms = 0.0
    if duration and picture_ms > duration:
        picture_ms = float(duration)
        replay_ms = replay_time_ms(picture_ms, offset, speed)
    section = _section_at(sections, replay_ms)
    lead = _lead(section, players, recorder)
    position = None
    position_note = "추출 결과가 없습니다."
    events: list[dict[str, Any]] = []
    section_counts: dict[str, int] = {}
    if extraction_dir is not None:
        position, position_note = _position(extraction_dir, lead, replay_ms)
        if refined_events is not None:
            events, section_counts = _refined_nearby(refined_events, replay_ms, section, window_ms)
        else:
            events, section_counts = _events(
                extraction_dir,
                lead,
                replay_ms,
                section,
                window_ms,
            )
    return {
        "format": "ai-cinematic-director.sync-lookup",
        "formatVersion": 1,
        "notReplayModFormat": True,
        "note": "같은 시각의 분석 영상과 추출된 게임 데이터입니다. 위치는 보간하지 않습니다.",
        "videoTimeMs": round(picture_ms, 3),
        "replayTimeMs": replay_ms,
        "replayDurationMs": duration_ms,
        "videoDurationMs": duration,
        "replayInRange": duration_ms is None or 0 <= replay_ms <= duration_ms,
        "mapping": {
            "offsetMs": mapping.get("offsetMs", 0),
            "speed": mapping.get("speed", 1),
            "method": mapping.get("method", "default"),
            "formula": mapping.get("formula"),
            "note": mapping.get("note"),
        },
        "frame": _nearest_frame(manifest, picture_ms),
        "lead": lead,
        "position": position,
        "positionNote": position_note,
        "events": events,
        "eventWindowMs": window_ms,
        "section": _section_brief(section),
        "sectionEventCounts": section_counts,
        "sections": [_section_brief(item) for item in sections],
    }


def _section_at(sections: list[dict[str, Any]], replay_ms: int) -> dict[str, Any] | None:
    containing = [item for item in sections if int(item["start_ms"]) <= replay_ms < int(item["end_ms"])]
    if not containing:
        containing = [item for item in sections if int(item["start_ms"]) <= replay_ms <= int(item["end_ms"])]
    if not containing:
        return None
    return max(containing, key=lambda item: int(item["start_ms"]))


def _lead(
    section: dict[str, Any] | None,
    players: list[dict[str, Any]],
    recorder: dict[str, Any] | None,
) -> dict[str, Any] | None:
    uuid = None
    if section and section.get("lead_player_uuid"):
        uuid = section["lead_player_uuid"]
    elif recorder and recorder.get("uuid"):
        uuid = recorder["uuid"]
    if not uuid:
        return None
    found = next((player for player in players if player.get("uuid") == uuid), None)
    if found is None and recorder and recorder.get("uuid") == uuid:
        return {
            "uuid": uuid,
            "name": recorder.get("name"),
            "entityId": recorder.get("entityId"),
            "role": "recorder",
            "isRecorder": True,
        }
    if found is None:
        return {"uuid": uuid, "name": None, "entityId": None, "role": None, "isRecorder": False}
    return {
        "uuid": found.get("uuid"),
        "name": found.get("name"),
        "entityId": found.get("entityId"),
        "role": found.get("role"),
        "isRecorder": found.get("role") == "recorder",
    }


def _position(folder: Path, lead: dict[str, Any] | None, replay_ms: int) -> tuple[dict[str, Any] | None, str]:
    if lead is None:
        return None, "리드 플레이어가 없습니다."
    path = folder / "players.json"
    if not path.is_file():
        return None, "players.json 이 없습니다."
    document = json.loads(path.read_text(encoding="utf-8"))
    raw = next((item for item in document.get("players") or [] if item.get("uuid") == lead.get("uuid")), None)
    if raw is None:
        return None, "추출 결과에 이 플레이어가 없습니다."
    samples = [item for item in raw.get("positionSamples") or [] if int(item.get("t") or 0) > 0]
    samples.sort(key=lambda item: int(item["t"]))
    chosen = None
    for sample in samples:
        if int(sample["t"]) <= replay_ms:
            chosen = sample
        else:
            break
    if chosen is None:
        initial = (raw.get("initialState") or {}).get("lastPosition")
        if initial:
            return None, "이 시각 이전의 재생 중 위치가 없습니다. t=0 초기 위치는 재생 중 위치로 쓰지 않습니다."
        return None, "이 플레이어의 재생 중 위치가 없습니다."
    age = replay_ms - int(chosen["t"])
    note = "이 시각 이전의 마지막 위치 샘플입니다. 그 사이 값은 보간하지 않습니다."
    if age > 2000:
        note = f"이 위치는 {age}밀리초 전 샘플입니다. 그 사이 위치는 기록에 없습니다."
    kept = {
        "t": int(chosen["t"]),
        "x": chosen.get("x"),
        "y": chosen.get("y"),
        "z": chosen.get("z"),
        "yaw": chosen.get("yaw"),
        "pitch": chosen.get("pitch"),
        "headYaw": chosen.get("headYaw"),
        "source": chosen.get("source"),
        "sampleAgeMs": age,
    }
    return kept, note


def _refined_nearby(
    refined: list[dict[str, Any]],
    replay_ms: int,
    section: dict[str, Any] | None,
    window_ms: int,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    from cinematic_director.event_refine import public_event

    start = int(section["start_ms"]) if section else None
    end = int(section["end_ms"]) if section else None
    nearby: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for item in refined:
        stamp = int(item.get("t") or 0)
        public = public_event(item)
        kind = str(public.get("kind") or "")
        if start is not None and end is not None and start <= stamp < end:
            counts[kind] = counts.get(kind, 0) + 1
        if abs(stamp - replay_ms) > window_ms:
            continue
        nearby.append(
            {
                "t": stamp,
                "kind": kind,
                "label": public.get("label") or kind,
                "matchesLead": True,
                "deltaMs": stamp - replay_ms,
                "health": None,
                "food": None,
                "entityId": item.get("entityId"),
                "source": public.get("provenanceLabel"),
                "provenance": public.get("provenance") or [],
                "confidence": public.get("confidence"),
                "reason": public.get("reason"),
                "visuallyConfirmed": public.get("visuallyConfirmed"),
                "fallback": public.get("fallback"),
            }
        )
    nearby.sort(key=lambda item: (abs(item["deltaMs"]), item["t"]))
    return nearby[:24], counts


def _events(
    folder: Path,
    lead: dict[str, Any] | None,
    replay_ms: int,
    section: dict[str, Any] | None,
    window_ms: int,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    path = folder / "events.jsonl"
    if not path.is_file():
        return [], {}
    entity_id = None if lead is None else lead.get("entityId")
    is_recorder = bool(lead and lead.get("isRecorder"))
    nearby: list[dict[str, Any]] = []
    counts = {kind: 0 for kind in EVENT_KINDS}
    start = int(section["start_ms"]) if section else None
    end = int(section["end_ms"]) if section else None
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = event.get("kind")
            if kind not in EVENT_KINDS:
                continue
            stamp = int(event.get("t") or 0)
            if start is not None and end is not None and start <= stamp < end:
                counts[kind] = counts.get(kind, 0) + 1
            if abs(stamp - replay_ms) > window_ms:
                continue
            match = _matches_lead(event, entity_id, is_recorder)
            nearby.append(
                {
                    "t": stamp,
                    "kind": kind,
                    "label": KIND_LABEL.get(kind, kind),
                    "matchesLead": match,
                    "deltaMs": stamp - replay_ms,
                    "health": event.get("health"),
                    "food": event.get("food"),
                    "entityId": event.get("entityId", event.get("playerId")),
                    "source": event.get("source"),
                }
            )
    nearby.sort(key=lambda item: (abs(item["deltaMs"]), item["t"]))
    return nearby[:24], counts


def _matches_lead(event: dict[str, Any], entity_id: int | None, is_recorder: bool) -> bool:
    kind = event.get("kind")
    if kind == "health":
        return is_recorder
    if kind == "death":
        return entity_id is not None and event.get("playerId") == entity_id
    if kind in {"hurt_animation", "damage_event"}:
        return entity_id is not None and event.get("entityId") == entity_id
    if kind == "combat":
        return True
    return False


def _nearest_frame(manifest: dict[str, Any] | None, picture_ms: float) -> dict[str, Any] | None:
    if not manifest:
        return None
    frames = list(manifest.get("frames") or [])
    if not frames:
        return None
    chosen = min(frames, key=lambda item: abs(float(item.get("videoTimeMs") or 0) - picture_ms))
    return {
        "index": chosen.get("index"),
        "file": chosen.get("file"),
        "videoTimeMs": chosen.get("videoTimeMs"),
        "replayTimeMs": chosen.get("replayTimeMs"),
        "width": chosen.get("width"),
        "height": chosen.get("height"),
    }


def _section_brief(section: dict[str, Any] | None) -> dict[str, Any] | None:
    if section is None:
        return None
    return {
        "id": section["id"],
        "startMs": section["start_ms"],
        "endMs": section["end_ms"],
        "label": section["label"],
        "leadPlayerUuid": section.get("lead_player_uuid"),
    }


def load_manifest_for_video(workspace: Path, video_id: str) -> dict[str, Any] | None:
    return read_manifest(frames_dir(workspace, video_id) / "manifest.json")


def frames_dir(workspace: Path, video_id: str) -> Path:
    return workspace / "videos" / video_id / "frames"


def mapping_path(workspace: Path, video_id: str) -> Path:
    return workspace / "videos" / video_id / "time_mapping.json"
