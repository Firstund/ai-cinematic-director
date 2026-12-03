"""Per-section lead player. Stored in SQLite. This is our JSON, not ReplayMod."""

from __future__ import annotations

from typing import Any

from cinematic_director.db import Database, new_id
from cinematic_director.errors import UserFacingError
from cinematic_director.spans import SPAN_GAP_NOTE, coverage

DIRECTING_FORMAT = "ai-cinematic-director.directing"
DIRECTING_NOTE = (
    "이 JSON은 AI 시네마틱 디렉터의 촬영 구간입니다. ReplayMod의 timelines.json 이 아닙니다."
)


def load_players(raw_players: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from cinematic_director.spans import position_spans

    players = []
    for raw in raw_players:
        samples = list(raw.get("positionSamples") or [])
        initial = raw.get("initialState") or {}
        last_position = initial.get("lastPosition")
        players.append(
            {
                "role": raw.get("role") or "other",
                "name": raw.get("name"),
                "uuid": raw.get("uuid"),
                "entityId": raw.get("entityId"),
                "entityIdSource": raw.get("entityIdSource"),
                "entityIdNote": raw.get("entityIdNote"),
                "nameRecorded": bool(raw.get("nameRecorded", raw.get("name"))),
                "positionSpans": position_spans(samples),
                "positionSampleCount": sum(1 for sample in samples if int(sample.get("t") or 0) > 0),
                "headSampleCount": len(raw.get("headSamples") or []),
                "initialState": {
                    "positionSampleCount": int(initial.get("positionSampleCount") or 0),
                    "headSampleCount": int(initial.get("headSampleCount") or 0),
                    "hasPosition": last_position is not None,
                    "lastPosition": last_position,
                },
            }
        )
    return players


def summary_from_output(output_dir: str) -> dict[str, Any]:
    import json
    from pathlib import Path

    folder = Path(output_dir)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    players_file = json.loads((folder / "players.json").read_text(encoding="utf-8"))
    if manifest.get("notReplayModFormat") is not True:
        raise UserFacingError("추출 결과 형식이 이 프로그램의 형식이 아닙니다.")
    meta = manifest.get("meta") or {}
    return {
        "format": manifest.get("format"),
        "formatVersion": manifest.get("formatVersion"),
        "notReplayModFormat": True,
        "extractorVersion": manifest.get("extractorVersion"),
        "inputSha256": manifest.get("inputSha256"),
        "timeModel": manifest.get("timeModel") or {},
        "counts": manifest.get("counts") or {},
        "recorder": manifest.get("recorder"),
        "meta": {
            "durationMs": meta.get("durationMs"),
            "mcVersion": meta.get("mcVersion"),
            "rawProtocol": meta.get("rawProtocol"),
            "generator": meta.get("generator"),
            "serverName": meta.get("serverName"),
            "singleplayer": meta.get("singleplayer"),
            "viewDistance": meta.get("viewDistance"),
            "dimension": meta.get("dimension"),
        },
        "players": load_players(list(players_file.get("players") or [])),
        "spanGapNote": SPAN_GAP_NOTE,
        "errorCount": manifest.get("errorCount") or 0,
    }


def ensure_default_section(db: Database, project_id: str, replay_id: str, summary: dict[str, Any]) -> None:
    if db.section_list(project_id, replay_id):
        return
    duration = int((summary.get("timeModel") or {}).get("durationMs") or 0)
    if duration <= 0:
        return
    recorder = _recorder(summary.get("players") or [])
    lead = recorder["uuid"] if recorder else None
    db.section_insert(
        new_id(),
        project_id,
        replay_id,
        0,
        duration,
        "전체",
        lead,
        source="default",
        locked=0,
    )


def timeline_document(db: Database, project_id: str, replay_id: str) -> dict[str, Any]:
    extraction = db.extraction_latest(project_id, replay_id)
    if extraction is None:
        raise UserFacingError(
            "아직 추출 결과가 없습니다. 먼저 플레이어와 사건을 추출하세요.",
            status_code=404,
            code="no_extraction",
        )
    summary = extraction["summary"]
    players = list(summary.get("players") or [])
    duration = int((summary.get("timeModel") or {}).get("durationMs") or 0)
    rows = db.section_list(project_id, replay_id)
    sections = [_present(row, players, rows) for row in rows]
    return {
        "format": DIRECTING_FORMAT,
        "formatVersion": 1,
        "notReplayModFormat": True,
        "note": DIRECTING_NOTE,
        "projectId": project_id,
        "replayId": replay_id,
        "sha256": extraction["sha256"],
        "durationMs": duration,
        "timeModel": summary.get("timeModel") or {},
        "counts": summary.get("counts") or {},
        "meta": summary.get("meta") or {},
        "recorder": summary.get("recorder"),
        "spanGapNote": summary.get("spanGapNote") or SPAN_GAP_NOTE,
        "players": players,
        "sections": sections,
    }


def add_section(
    db: Database,
    project_id: str,
    replay_id: str,
    start_ms: int,
    end_ms: int,
    label: str | None,
    lead_uuid: str | None,
) -> dict[str, Any]:
    summary, players, duration = _loaded(db, project_id, replay_id)
    _check_bounds(start_ms, end_ms, duration)
    if lead_uuid is None:
        recorder = _recorder(players)
        if recorder is not None and coverage(start_ms, end_ms, recorder["positionSpans"]) != "none":
            lead_uuid = recorder["uuid"]
    else:
        _require_selectable(players, lead_uuid, start_ms, end_ms)
    text = (label or "").strip() or _next_label(db, project_id, replay_id)
    db.section_insert(new_id(), project_id, replay_id, start_ms, end_ms, text, lead_uuid)
    del summary
    return timeline_document(db, project_id, replay_id)


def update_section(
    db: Database,
    section_id: str,
    *,
    start_ms: int | None,
    end_ms: int | None,
    label: str | None,
    lead_uuid: str | None,
    clear_lead: bool,
    unlock: bool = False,
) -> dict[str, Any]:
    row = db.section_get(section_id)
    if row is None:
        raise UserFacingError("구간을 찾지 못했습니다.", status_code=404, code="not_found")
    _summary, players, duration = _loaded(db, row["project_id"], row["replay_id"])
    if unlock and start_ms is None and end_ms is None and label is None and lead_uuid is None and not clear_lead:
        db.section_update(
            section_id,
            row["start_ms"],
            row["end_ms"],
            row["label"],
            row["lead_player_uuid"],
            source="default",
            locked=0,
            lead_locked=0,
        )
        return timeline_document(db, row["project_id"], row["replay_id"])
    start = row["start_ms"] if start_ms is None else start_ms
    end = row["end_ms"] if end_ms is None else end_ms
    _check_bounds(start, end, duration)
    text = row["label"] if label is None else label.strip()
    if not text:
        raise UserFacingError("구간 이름을 입력해 주세요.")
    lead = row["lead_player_uuid"]
    times_changed = start != row["start_ms"] or end != row["end_ms"]
    lead_changed = False
    if clear_lead:
        lead = None
        lead_changed = row["lead_player_uuid"] is not None
    elif lead_uuid is not None:
        _require_selectable(players, lead_uuid, start, end)
        lead_changed = lead_uuid != row["lead_player_uuid"]
        lead = lead_uuid
    elif times_changed and lead is not None:
        before = coverage(row["start_ms"], row["end_ms"], _spans(players, lead))
        after = coverage(start, end, _spans(players, lead))
        if after == "none" and before != "none":
            _require_selectable(players, lead, start, end)
    db.section_update(
        section_id,
        start,
        end,
        text,
        lead,
        source="user",
        locked=1,
        lead_locked=1 if lead_changed or row["lead_locked"] else 0,
    )
    return timeline_document(db, row["project_id"], row["replay_id"])


def delete_section(db: Database, section_id: str) -> dict[str, Any]:
    row = db.section_get(section_id)
    if row is None:
        raise UserFacingError("구간을 찾지 못했습니다.", status_code=404, code="not_found")
    db.section_delete(section_id)
    return timeline_document(db, row["project_id"], row["replay_id"])


def split_section(db: Database, section_id: str, at_ms: int | None) -> dict[str, Any]:
    row = db.section_get(section_id)
    if row is None:
        raise UserFacingError("구간을 찾지 못했습니다.", status_code=404, code="not_found")
    _summary, players, _duration = _loaded(db, row["project_id"], row["replay_id"])
    at = (row["start_ms"] + row["end_ms"]) // 2 if at_ms is None else at_ms
    if not (row["start_ms"] < at < row["end_ms"]):
        raise UserFacingError("나누는 시각은 구간의 시작과 끝 사이여야 합니다.")
    lead = row["lead_player_uuid"]
    if lead is not None and coverage(at, row["end_ms"], _spans(players, lead)) == "none":
        lead = None
    db.section_update(
        section_id,
        row["start_ms"],
        at,
        row["label"],
        row["lead_player_uuid"],
        source="user",
        locked=1,
        lead_locked=1 if row["lead_locked"] else 0,
    )
    # The shortened first half may now exclude the previous lead.
    if row["lead_player_uuid"] is not None and coverage(row["start_ms"], at, _spans(players, row["lead_player_uuid"])) == "none":
        db.section_update(
            section_id,
            row["start_ms"],
            at,
            row["label"],
            None,
            source="user",
            locked=1,
            lead_locked=1,
        )
    db.section_insert(
        new_id(),
        row["project_id"],
        row["replay_id"],
        at,
        row["end_ms"],
        _next_label(db, row["project_id"], row["replay_id"]),
        lead,
    )
    return timeline_document(db, row["project_id"], row["replay_id"])


def _loaded(db: Database, project_id: str, replay_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
    extraction = db.extraction_latest(project_id, replay_id)
    if extraction is None:
        raise UserFacingError("아직 추출 결과가 없습니다. 먼저 플레이어와 사건을 추출하세요.", code="no_extraction")
    summary = extraction["summary"]
    players = list(summary.get("players") or [])
    duration = int((summary.get("timeModel") or {}).get("durationMs") or 0)
    return summary, players, duration


def _check_bounds(start_ms: int, end_ms: int, duration: int) -> None:
    if start_ms < 0 or end_ms > duration or start_ms >= end_ms:
        raise UserFacingError(
            f"구간은 0밀리초 이상, {duration}밀리초 이하이고, 시작이 끝보다 앞서야 합니다."
        )


def _require_selectable(players: list[dict[str, Any]], lead_uuid: str, start_ms: int, end_ms: int) -> None:
    player = _player(players, lead_uuid)
    if player is None:
        raise UserFacingError("고른 플레이어가 이 리플레이에 없습니다.")
    kind = coverage(start_ms, end_ms, player["positionSpans"])
    if kind == "none":
        name = player["name"] or player["uuid"]
        raise UserFacingError(
            f"{name} 의 위치는 이 구간에 기록되어 있지 않습니다. 리드로 고를 수 없습니다.",
            code="no_position",
        )


def _present(row: dict[str, Any], players: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, Any]:
    lead = _player(players, row["lead_player_uuid"]) if row["lead_player_uuid"] else None
    kind = "none"
    if lead is not None:
        kind = coverage(row["start_ms"], row["end_ms"], lead["positionSpans"])
    warning = _warning(lead, kind)
    return {
        "id": row["id"],
        "startMs": row["start_ms"],
        "endMs": row["end_ms"],
        "label": row["label"],
        "leadPlayerUuid": row["lead_player_uuid"],
        "lead": _public_player(lead) if lead else None,
        "leadCoverage": kind if lead else "none",
        "leadWarning": warning,
        "usable": lead is not None and kind != "none",
        "overlaps": _overlaps(row, rows),
        "playerChoices": [_choice(player, row["start_ms"], row["end_ms"]) for player in players],
        "kind": row.get("kind"),
        "source": row.get("source") or "default",
        "confidence": row.get("confidence"),
        "locked": bool(row.get("locked")),
        "leadLocked": bool(row.get("lead_locked")),
        "evidence": _evidence_items(row.get("evidence")),
        "leadWhy": _lead_why(row.get("evidence")),
        "leadAmbiguous": _lead_ambiguous(row.get("evidence")),
        "fusionNotice": _fusion_notice(row.get("evidence")),
        "boundaries": _boundaries(row.get("evidence")),
    }


def _choice(player: dict[str, Any], start_ms: int, end_ms: int) -> dict[str, Any]:
    kind = coverage(start_ms, end_ms, player["positionSpans"])
    return {
        "uuid": player["uuid"],
        "name": player["name"],
        "entityId": player["entityId"],
        "role": player["role"],
        "coverage": kind,
        "selectable": kind != "none",
    }


def _warning(player: dict[str, Any] | None, kind: str) -> str | None:
    if player is None:
        return "이 구간의 리드 플레이어를 아직 고르지 않았습니다."
    name = player["name"] or player["uuid"]
    if kind == "none":
        return f"{name} 의 위치는 이 구간에 없습니다. 다른 사람을 고르거나 구간을 옮기세요."
    if kind == "partial":
        tail = ""
        if player["role"] != "recorder":
            tail = " 다른 플레이어는 녹화한 사람의 시야 안에서만 기록됩니다."
        return f"{name} 의 위치는 이 구간의 일부에만 기록되어 있습니다.{tail}"
    if player["role"] != "recorder":
        return "이 플레이어의 위치는 녹화한 사람의 시야 안에 있을 때만 기록됩니다."
    return None


def _overlaps(row: dict[str, Any], rows: list[dict[str, Any]]) -> bool:
    for other in rows:
        if other["id"] == row["id"]:
            continue
        if row["start_ms"] < other["end_ms"] and other["start_ms"] < row["end_ms"]:
            return True
    return False


def _public_player(player: dict[str, Any]) -> dict[str, Any]:
    return {
        "role": player["role"],
        "name": player["name"],
        "uuid": player["uuid"],
        "entityId": player["entityId"],
    }


def _player(players: list[dict[str, Any]], uuid: str | None) -> dict[str, Any] | None:
    if not uuid:
        return None
    for player in players:
        if player["uuid"] == uuid:
            return player
    return None


def _spans(players: list[dict[str, Any]], uuid: str) -> list[dict[str, Any]]:
    player = _player(players, uuid)
    if player is None:
        return []
    return list(player["positionSpans"])


def _recorder(players: list[dict[str, Any]]) -> dict[str, Any] | None:
    for player in players:
        if player.get("role") == "recorder":
            return player
    return players[0] if players else None


def _next_label(db: Database, project_id: str, replay_id: str) -> str:
    count = len(db.section_list(project_id, replay_id)) + 1
    return f"구간 {count}"


def _evidence_items(evidence: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(evidence, dict):
        return []
    items = evidence.get("items")
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)][:40]


def _lead_why(evidence: dict[str, Any] | None) -> list[str]:
    if not isinstance(evidence, dict):
        return []
    why = evidence.get("leadWhy")
    if not isinstance(why, list):
        return []
    return [str(item) for item in why][:12]


def _lead_ambiguous(evidence: dict[str, Any] | None) -> bool:
    return bool(isinstance(evidence, dict) and evidence.get("leadAmbiguous"))


def _fusion_notice(evidence: dict[str, Any] | None) -> str | None:
    if not isinstance(evidence, dict):
        return None
    note = evidence.get("fusionNotice")
    return str(note) if isinstance(note, str) and note else None


def _boundaries(evidence: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(evidence, dict) or not isinstance(evidence.get("boundaries"), list):
        return []
    kept = []
    for item in evidence["boundaries"]:
        if isinstance(item, dict):
            kept.append(item)
        if len(kept) >= 8:
            break
    return kept
