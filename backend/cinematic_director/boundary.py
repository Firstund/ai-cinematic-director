"""Check an AI boundary suggestion against the replay. Never apply it alone.

Times must sit inside the replay and stay ordered. The result must not overlap
another section. Locked or user-edited sections are not changed. A suggestion
the geometry rejects cannot be accepted. Game events only mark whether the
suggestion is backed by something we extracted. They do not apply it.
"""

from __future__ import annotations

from typing import Any

from cinematic_director.db import Database, new_id
from cinematic_director.errors import UserFacingError

ACTIONS = frozenset({"keep", "split", "merge_next", "trim"})


def build_proposal(
    *,
    project_id: str,
    replay_id: str,
    section: dict[str, Any],
    sections: list[dict[str, Any]],
    duration_ms: int,
    analysis_id: str,
    suggestion: dict[str, Any],
    refined_start: int,
    refined_end: int,
    events: list[dict[str, Any]],
) -> dict[str, Any] | None:
    action = suggestion.get("action")
    if action == "keep":
        if abs(int(refined_start) - int(section["start_ms"])) <= 500 and abs(int(refined_end) - int(section["end_ms"])) <= 500:
            return None
        action = "trim"
    if action not in ACTIONS or action == "keep":
        return None
    payload = {
        "action": action,
        "at_ms": suggestion.get("at_ms"),
        "start_ms": suggestion.get("start_ms") if suggestion.get("start_ms") is not None else refined_start,
        "end_ms": suggestion.get("end_ms") if suggestion.get("end_ms") is not None else refined_end,
        "reason": suggestion.get("reason") or "",
    }
    validation = validate_proposal(section, sections, duration_ms, payload, events)
    status = "pending" if validation["acceptable"] else ("blocked" if validation["blocked"] else "invalid")
    return {
        "id": new_id(),
        "project_id": project_id,
        "replay_id": replay_id,
        "section_id": section["id"],
        "analysis_id": analysis_id,
        "action": action,
        "payload": payload,
        "validation": validation,
        "status": status,
    }


def validate_proposal(
    section: dict[str, Any],
    sections: list[dict[str, Any]],
    duration_ms: int,
    payload: dict[str, Any],
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    reasons: list[str] = []
    blocked = False
    if _locked(section):
        blocked = True
        reasons.append("이 구간은 직접 고쳤거나 잠겨 있어서 경계를 바꾸지 않습니다.")
    action = payload.get("action")
    simulated: list[tuple[int, int]] | None = None
    if action == "split":
        at = _int_or_none(payload.get("at_ms"))
        if at is None:
            reasons.append("나누는 시각이 없습니다.")
        elif not (int(section["start_ms"]) < at < int(section["end_ms"])):
            reasons.append("나누는 시각이 구간 안에 있지 않습니다.")
        elif not (0 <= at <= duration_ms):
            reasons.append("나누는 시각이 리플레이 밖에 있습니다.")
        else:
            simulated = _replace(sections, section["id"], [(int(section["start_ms"]), at), (at, int(section["end_ms"]))])
            reasons.extend(_order_reasons(simulated, duration_ms))
    elif action == "merge_next":
        nxt = _next_section(sections, section)
        if nxt is None:
            reasons.append("합칠 다음 구간이 없습니다.")
        elif _locked(nxt):
            blocked = True
            reasons.append("다음 구간이 잠겨 있어서 합치지 않습니다.")
        else:
            simulated = _replace(
                sections,
                section["id"],
                [(int(section["start_ms"]), int(nxt["end_ms"]))],
                drop_ids={nxt["id"]},
            )
            reasons.extend(_order_reasons(simulated, duration_ms))
    elif action == "trim":
        start = _int_or_none(payload.get("start_ms"))
        end = _int_or_none(payload.get("end_ms"))
        if start is None or end is None:
            reasons.append("다듬을 시작과 끝이 없습니다.")
        elif start >= end:
            reasons.append("다듬은 구간의 시작이 끝보다 앞섭니다.")
        elif start < 0 or end > duration_ms:
            reasons.append("다듬은 시각이 리플레이 밖에 있습니다.")
        elif end <= int(section["start_ms"]) or start >= int(section["end_ms"]):
            reasons.append("다듬은 범위가 원래 구간과 겹치지 않습니다.")
        else:
            simulated = _replace(sections, section["id"], [(start, end)])
            reasons.extend(_order_reasons(simulated, duration_ms))
    else:
        reasons.append("알 수 없는 경계 제안입니다.")
    hard = [reason for reason in reasons if "잠" not in reason]
    acceptable = not blocked and not hard and simulated is not None
    return {
        "acceptable": acceptable,
        "blocked": blocked,
        "reasons": reasons,
        "gameSupported": _game_supported(action, section, payload, events) if acceptable or blocked else False,
        "supportNote": _support_note(action, payload, events),
    }


def accept_proposal(db: Database, proposal_id: str) -> dict[str, Any]:
    from cinematic_director.timeline import timeline_document

    proposal = db.proposal_get(proposal_id)
    if proposal is None:
        raise UserFacingError("제안을 찾지 못했습니다.", status_code=404, code="not_found")
    if proposal["status"] != "pending":
        raise UserFacingError("이미 처리한 제안입니다.")
    section = db.section_get(proposal["section_id"])
    if section is None:
        raise UserFacingError("구간에 연결된 제안인데 그 구간이 없습니다.", status_code=404, code="not_found")
    rows = db.section_list(section["project_id"], section["replay_id"])
    duration = _duration(db, section["project_id"], section["replay_id"])
    events = _events_for(db, section)
    validation = validate_proposal(section, rows, duration, proposal["payload"], events)
    if not validation["acceptable"]:
        db.proposal_set_status(proposal_id, "blocked" if validation["blocked"] else "invalid")
        detail = " ".join(validation["reasons"]) or "이 제안은 지금 구간과 맞지 않습니다."
        raise UserFacingError(detail)
    _apply(db, section, rows, proposal["payload"])
    db.proposal_set_status(proposal_id, "accepted")
    db.proposal_supersede_pending(section["id"], except_id=proposal_id)
    return timeline_document(db, section["project_id"], section["replay_id"])


def reject_proposal(db: Database, proposal_id: str) -> dict[str, Any]:
    proposal = db.proposal_get(proposal_id)
    if proposal is None:
        raise UserFacingError("제안을 찾지 못했습니다.", status_code=404, code="not_found")
    if proposal["status"] != "pending":
        raise UserFacingError("이미 처리한 제안입니다.")
    db.proposal_set_status(proposal_id, "rejected")
    return db.proposal_get(proposal_id) or proposal


def _apply(db: Database, section: dict[str, Any], rows: list[dict[str, Any]], payload: dict[str, Any]) -> None:
    action = payload["action"]
    if action == "split":
        at = int(payload["at_ms"])
        db.section_update(
            section["id"],
            int(section["start_ms"]),
            at,
            section["label"],
            section["lead_player_uuid"],
            source="user",
            locked=1,
            lead_locked=1 if section.get("lead_locked") else 0,
        )
        db.section_insert(
            new_id(),
            section["project_id"],
            section["replay_id"],
            at,
            int(section["end_ms"]),
            _split_label(rows, section["label"]),
            section["lead_player_uuid"],
            kind=section.get("kind"),
            source="user",
            evidence=section.get("evidence"),
            confidence=section.get("confidence"),
            locked=1,
            lead_locked=1 if section.get("lead_locked") else 0,
        )
        return
    if action == "merge_next":
        nxt = _next_section(rows, section)
        if nxt is None:
            raise UserFacingError("합칠 다음 구간이 없습니다.")
        db.section_update(
            section["id"],
            int(section["start_ms"]),
            int(nxt["end_ms"]),
            section["label"],
            section["lead_player_uuid"],
            source="user",
            locked=1,
            lead_locked=1 if section.get("lead_locked") else 0,
        )
        db.section_delete(nxt["id"])
        db.proposal_supersede_pending(nxt["id"])
        return
    if action == "trim":
        db.section_update(
            section["id"],
            int(payload["start_ms"]),
            int(payload["end_ms"]),
            section["label"],
            section["lead_player_uuid"],
            source="user",
            locked=1,
            lead_locked=1 if section.get("lead_locked") else 0,
        )
        return
    raise UserFacingError("적용할 수 없는 제안입니다.")


def _locked(section: dict[str, Any]) -> bool:
    return bool(section.get("locked")) or section.get("source") == "user"


def _next_section(sections: list[dict[str, Any]], section: dict[str, Any]) -> dict[str, Any] | None:
    later = [row for row in sections if int(row["start_ms"]) > int(section["start_ms"]) and row["id"] != section["id"]]
    if not later:
        return None
    return min(later, key=lambda row: int(row["start_ms"]))


def _replace(
    sections: list[dict[str, Any]],
    section_id: str,
    pieces: list[tuple[int, int]],
    drop_ids: set[str] | None = None,
) -> list[tuple[int, int]]:
    drop = set(drop_ids or set())
    drop.add(section_id)
    ranges = [(int(row["start_ms"]), int(row["end_ms"])) for row in sections if row["id"] not in drop]
    ranges.extend(pieces)
    ranges.sort()
    return ranges


def _order_reasons(ranges: list[tuple[int, int]], duration_ms: int) -> list[str]:
    reasons = []
    previous_end = None
    for start, end in ranges:
        if start >= end:
            reasons.append("구간의 시간 순서가 맞지 않습니다.")
        if start < 0 or end > duration_ms:
            reasons.append("구간이 리플레이 밖에 있습니다.")
        if previous_end is not None and start < previous_end:
            reasons.append("겹치는 구간이 생깁니다.")
        previous_end = end if previous_end is None else max(previous_end, end)
    return reasons


def _game_supported(action: str | None, section: dict[str, Any], payload: dict[str, Any], events: list[dict[str, Any]]) -> bool:
    if action == "split":
        at = _int_or_none(payload.get("at_ms"))
        return at is not None and _event_near(events, at, 2000, {"damage_event", "hurt_animation", "death", "block_change"})
    if action == "merge_next":
        boundary = int(section["end_ms"])
        return not _event_near(events, boundary, 1000, {"death"})
    if action == "trim":
        start = int(section["start_ms"])
        end = int(section["end_ms"])
        new_start = int(payload["start_ms"])
        new_end = int(payload["end_ms"])
        removed = _events_between(events, start, new_start) + _events_between(events, new_end, end)
        return not any(item.get("kind") in {"damage_event", "hurt_animation", "death"} for item in removed)
    return False


def _support_note(action: str | None, payload: dict[str, Any], events: list[dict[str, Any]]) -> str:
    if action == "split":
        at = _int_or_none(payload.get("at_ms"))
        if at is not None and _event_near(events, at, 2000, {"damage_event", "hurt_animation", "death", "block_change"}):
            return "나누는 시각 근처에 피격, 사망, 또는 블록 변경이 있습니다."
        return "나누는 시각 근처에 그런 사건은 없습니다."
    if action == "merge_next":
        return "경계에 사망이 없으면 게임 데이터가 합치기를 막지는 않습니다. 그래도 자동으로 적용하지 않습니다."
    if action == "trim":
        return "잘라 내는 쪽에 피격이나 사망이 있는지는 따로 표시합니다. 적용은 사용자가 고릅니다."
    return ""


def _event_near(events: list[dict[str, Any]], moment: int, window: int, kinds: set[str]) -> bool:
    return any(item.get("kind") in kinds and abs(int(item.get("t") or 0) - moment) <= window for item in events)


def _events_between(events: list[dict[str, Any]], start: int, end: int) -> list[dict[str, Any]]:
    if end <= start:
        return []
    return [item for item in events if start <= int(item.get("t") or 0) < end]


def _events_for(db: Database, section: dict[str, Any]) -> list[dict[str, Any]]:
    extraction = db.extraction_latest(section["project_id"], section["replay_id"])
    if extraction is None:
        return []
    from pathlib import Path

    path = Path(extraction["output_dir"]) / "events.jsonl"
    if not path.is_file():
        return []
    import json

    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            continue
        events.append(raw)
    return events


def _duration(db: Database, project_id: str, replay_id: str) -> int:
    extraction = db.extraction_latest(project_id, replay_id)
    if extraction is None:
        raise UserFacingError("추출 결과가 없습니다.", code="no_extraction")
    summary = extraction["summary"]
    return int((summary.get("timeModel") or {}).get("durationMs") or 0)


def _split_label(rows: list[dict[str, Any]], label: str) -> str:
    used = {row["label"] for row in rows}
    base = f"{label} 나눔"
    if base not in used:
        return base
    number = 2
    while f"{base} {number}" in used:
        number += 1
    return f"{base} {number}"


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None
