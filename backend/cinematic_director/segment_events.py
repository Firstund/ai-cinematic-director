"""Rule-based first pass over extracted gameplay. This does not call a model.

Thresholds are initial guesses from the Phase 3 spec. They are not measured
facts. Every segment keeps source=rule and confidence=provisional.

Only events the extractor actually wrote can become combat, chase, flee,
encounter, build, explore, or rest. Item pickup and player interaction are
not in the extraction, so this pass never emits them. A position gap is
unknown, not a made-up action. Dimension changes are not in the extraction,
so they are not used as cuts.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from cinematic_director.config import repo_root
from cinematic_director.db import Database, new_id
from cinematic_director.errors import UserFacingError
from cinematic_director.spans import position_spans

RULE_VERSION = "phase3-segment-1"
BUCKET_MS = 1000
MOB_RADIUS = 16.0
COMBAT_GAP_MS = 5000
COMBAT_PAD_MS = 3000
ENCOUNTER_PAD_MS = 2000
ENCOUNTER_LOOKAHEAD_MS = 5000
CHASE_MIN_MS = 4000
CHASE_SPEED = 5.5
CHASE_DELTA = 0.3
BUILD_MIN_MS = 10_000
REST_MIN_MS = 10_000
REST_SPEED = 0.4
EXPLORE_SPEED = 0.4
MIN_SEGMENT_MS = 3000
MAX_SEGMENT_MS = 90_000
POSITION_GAP_MS = 10_000
LEAD_COVERAGE = 0.70
LEAD_TIE = 0.10

RULE_KINDS = ("combat", "chase", "flee", "encounter", "build", "explore", "rest", "unknown")
PRIORITY = ("combat", "chase", "flee", "build", "encounter", "explore", "rest")
KIND_LABEL = {
    "combat": "전투",
    "chase": "추격",
    "flee": "도주",
    "encounter": "몬스터 조우",
    "build": "건축",
    "explore": "탐험",
    "rest": "휴식",
    "unknown": "기록 공백",
}

HOSTILE_TYPES = frozenset({"hostile", "mob", "animal"})


@dataclass
class Sample:
    t: int
    x: float
    y: float
    z: float
    line: int


@dataclass
class GameEvent:
    t: int
    kind: str
    line: int
    entity_id: int | None = None
    player_id: int | None = None
    cause_entity_id: int | None = None
    direct_entity_id: int | None = None


@dataclass
class EntityInfo:
    entity_id: int
    type_name: str | None
    type_name_source: str | None
    hostile: bool


@dataclass
class PlayerInfo:
    uuid: str
    name: str | None
    entity_id: int | None
    role: str
    samples: list[Sample] = field(default_factory=list)


@dataclass
class World:
    duration_ms: int
    players: list[PlayerInfo]
    events: list[GameEvent]
    entities: dict[int, EntityInfo]
    tracks: dict[int, list[Sample]]


def load_world(folder: Path) -> World:
    manifest_path = folder / "manifest.json"
    if not manifest_path.is_file():
        raise UserFacingError("추출 폴더에 manifest.json 이 없습니다.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    duration = int(((manifest.get("timeModel") or {}).get("durationMs")) or (manifest.get("meta") or {}).get("durationMs") or 0)
    if duration <= 0:
        raise UserFacingError("리플레이 길이를 추출 결과에서 읽지 못했습니다.")
    players = _players(folder / "players.json")
    entities = _entities(folder / "entities.jsonl", {player.entity_id for player in players if player.entity_id is not None})
    return World(
        duration_ms=duration,
        players=players,
        events=_events(folder / "events.jsonl"),
        entities=entities,
        tracks=_tracks(folder / "tracks.jsonl"),
    )


def segment_world(world: World) -> list[dict[str, Any]]:
    """Return provisional segments that cover [0, duration]."""
    seconds = _second_count(world.duration_ms)
    features = [_blank() for _ in range(seconds)]
    _fill_events(features, world)
    _fill_motion(features, world)
    _fill_mobs(features, world)
    cuts = _hard_cuts(world)
    labels = [None] * seconds
    span_of = [-1] * seconds
    span_bounds: list[tuple[int, int]] = []
    for span_id, (start_ms, end_ms) in enumerate(_spans_from_cuts(cuts, world.duration_ms)):
        span_bounds.append((start_ms, end_ms))
        indexes = [
            index
            for index in range(seconds)
            if start_ms <= index * BUCKET_MS + BUCKET_MS // 2 < end_ms
        ]
        if not indexes:
            continue
        for index in indexes:
            span_of[index] = span_id
        if _is_gap(world, start_ms, end_ms):
            for index in indexes:
                labels[index] = "unknown"
            continue
        _paint(labels, indexes, features)
    ranges = _labels_to_ranges(labels, span_of, span_bounds, world.duration_ms)
    ranges = _merge_short(ranges)
    ranges = _split_long(ranges, features, world.duration_ms)
    described = [_describe(world, start, end, kind, span) for start, end, kind, span in ranges]
    return [item for item in described if item["end_ms"] > item["start_ms"]]


def apply_rule_segments(db: Database, project_id: str, replay_id: str) -> dict[str, Any]:
    from cinematic_director.timeline import timeline_document

    extraction = db.extraction_latest(project_id, replay_id)
    if extraction is None:
        raise UserFacingError("아직 추출 결과가 없습니다. 먼저 플레이어와 사건을 추출하세요.", code="no_extraction")
    world = load_world(Path(extraction["output_dir"]))
    rows = db.section_list(project_id, replay_id)
    locked = [row for row in rows if _row_locked(row)]
    unlocked = [row for row in rows if not _row_locked(row)]
    proposed = segment_world(world)
    clipped = _clip_to_free(proposed, locked, world.duration_ms)
    pieces = [
        _describe(world, item["start_ms"], item["end_ms"], item["kind"], int(item["evidence"].get("spanId") or 0))
        for item in clipped
    ]
    for row in unlocked:
        db.proposal_supersede_pending(row["id"])
        db.section_delete(row["id"])
    used = {row["label"] for row in locked}
    for piece in pieces:
        label = _unique_label(piece["label"], used)
        used.add(label)
        lead = piece["lead_player_uuid"]
        db.section_insert(
            new_id(),
            project_id,
            replay_id,
            piece["start_ms"],
            piece["end_ms"],
            label,
            lead,
            kind=piece["kind"],
            source="rule",
            evidence=piece["evidence"],
            confidence="provisional",
            locked=0,
            lead_locked=0,
        )
    return timeline_document(db, project_id, replay_id)


def _row_locked(row: dict[str, Any]) -> bool:
    return bool(row.get("locked")) or row.get("source") == "user"


def _blank() -> dict[str, Any]:
    return {
        "dmg": 0,
        "death": 0,
        "block": 0,
        "speed": None,
        "mobs": 0,
        "nearest": None,
        "has_sample": False,
    }


def _second_count(duration_ms: int) -> int:
    return max(1, (duration_ms + BUCKET_MS - 1) // BUCKET_MS)


def _fill_events(features: list[dict[str, Any]], world: World) -> None:
    for event in world.events:
        if event.t <= 0 or event.t > world.duration_ms:
            continue
        index = min(event.t // BUCKET_MS, len(features) - 1)
        if event.kind in {"damage_event", "hurt_animation"}:
            features[index]["dmg"] += 1
        elif event.kind == "death":
            features[index]["death"] += 1
        elif event.kind == "block_change":
            features[index]["block"] += 1


def _fill_motion(features: list[dict[str, Any]], world: World) -> None:
    recorder = _recorder(world)
    if recorder is None:
        return
    samples = recorder.samples
    for left, right in zip(samples, samples[1:]):
        dt = right.t - left.t
        if dt <= 0 or dt > POSITION_GAP_MS:
            continue
        speed = _distance(left, right) / (dt / 1000)
        start = left.t // BUCKET_MS
        end = right.t // BUCKET_MS
        for index in range(start, min(end + 1, len(features))):
            previous = features[index]["speed"]
            features[index]["speed"] = speed if previous is None else max(previous, speed)
            features[index]["has_sample"] = True
    for sample in samples:
        index = min(sample.t // BUCKET_MS, len(features) - 1)
        features[index]["has_sample"] = True


def _fill_mobs(features: list[dict[str, Any]], world: World) -> None:
    recorder = _recorder(world)
    if recorder is None:
        return
    recorder_at = _sample_index(recorder.samples)
    hostile_ids = [entity_id for entity_id, info in world.entities.items() if info.hostile]
    entity_at = {entity_id: _sample_index(world.tracks.get(entity_id, [])) for entity_id in hostile_ids}
    for index, bucket in enumerate(features):
        here = recorder_at.get(index)
        if here is None:
            continue
        nearest = None
        count = 0
        for entity_id, indexed in entity_at.items():
            sample = indexed.get(index)
            if sample is None:
                continue
            distance = _distance(here, sample)
            if distance <= MOB_RADIUS:
                count += 1
            if nearest is None or distance < nearest:
                nearest = distance
        bucket["mobs"] = count
        bucket["nearest"] = nearest


def _hard_cuts(world: World) -> list[int]:
    cuts = {0, world.duration_ms}
    for event in world.events:
        if event.kind == "death" and 0 < event.t < world.duration_ms:
            # Cut on the next 1 second boundary so the death second stays on one side.
            boundary = ((event.t // BUCKET_MS) + 1) * BUCKET_MS
            cuts.add(min(world.duration_ms, max(boundary, event.t + 1)))
    recorder = _recorder(world)
    if recorder is not None:
        samples = recorder.samples
        for left, right in zip(samples, samples[1:]):
            if right.t - left.t > POSITION_GAP_MS:
                cuts.add(left.t)
                cuts.add(right.t)
    return sorted(cuts)


def _spans_from_cuts(cuts: list[int], duration_ms: int) -> list[tuple[int, int]]:
    spans = []
    for start, end in zip(cuts, cuts[1:]):
        if end > start:
            spans.append((start, min(end, duration_ms)))
    if not spans:
        spans.append((0, duration_ms))
    return spans


def _is_gap(world: World, start_ms: int, end_ms: int) -> bool:
    recorder = _recorder(world)
    if recorder is None or len(recorder.samples) < 2:
        return False
    for left, right in zip(recorder.samples, recorder.samples[1:]):
        if right.t - left.t <= POSITION_GAP_MS:
            continue
        if start_ms >= left.t and end_ms <= right.t and end_ms - start_ms >= POSITION_GAP_MS:
            return True
    return False


def _paint(labels: list[str | None], indexes: list[int], features: list[dict[str, Any]]) -> None:
    index_set = set(indexes)
    combat = _combat_seconds(indexes, features)
    chase, flee = _chase_seconds(indexes, features)
    build = _runs_at_least(indexes, features, lambda bucket: bucket["block"] >= 1, BUILD_MIN_MS)
    encounter = _encounter_seconds(indexes, features, combat)
    explore = [index for index in indexes if _speed(features[index]) >= EXPLORE_SPEED]
    rest = _runs_at_least(
        indexes,
        features,
        lambda bucket: bucket["has_sample"] and _speed(bucket) < REST_SPEED and bucket["dmg"] == 0 and bucket["death"] == 0 and bucket["block"] == 0,
        REST_MIN_MS,
    )
    order = {
        "combat": combat,
        "chase": chase,
        "flee": flee,
        "build": build,
        "encounter": encounter,
        "explore": explore,
        "rest": rest,
    }
    for kind in PRIORITY:
        for index in order[kind]:
            if index in index_set and labels[index] is None:
                labels[index] = kind
    for index in indexes:
        if labels[index] is None:
            if features[index]["has_sample"] and _speed(features[index]) >= EXPLORE_SPEED:
                labels[index] = "explore"
            else:
                labels[index] = "unknown"


def _combat_seconds(indexes: list[int], features: list[dict[str, Any]]) -> list[int]:
    hot = [index for index in indexes if features[index]["dmg"] > 0 or features[index]["death"] > 0]
    if not hot:
        return []
    groups: list[list[int]] = [[hot[0]]]
    for index in hot[1:]:
        if (index - groups[-1][-1]) * BUCKET_MS <= COMBAT_GAP_MS:
            groups[-1].append(index)
        else:
            groups.append([index])
    chosen: list[int] = []
    index_set = set(indexes)
    for group in groups:
        start = group[0] * BUCKET_MS
        end = (group[-1] + 1) * BUCKET_MS
        count = 0
        died = False
        for index in range(group[0], group[-1] + 1):
            count += features[index]["dmg"] + features[index]["death"]
            died = died or features[index]["death"] > 0
        if count < 2 and not died:
            continue
        pad_start = start - COMBAT_PAD_MS
        pad_end = end + COMBAT_PAD_MS
        for index in indexes:
            moment = index * BUCKET_MS
            if pad_start <= moment < pad_end and index in index_set:
                chosen.append(index)
    return chosen


def _chase_seconds(indexes: list[int], features: list[dict[str, Any]]) -> tuple[list[int], list[int]]:
    closing: list[int] = []
    opening: list[int] = []
    previous = None
    for index in indexes:
        bucket = features[index]
        nearest = bucket["nearest"]
        if previous is not None and nearest is not None and _speed(bucket) >= CHASE_SPEED:
            delta = nearest - previous
            if delta <= -CHASE_DELTA:
                closing.append(index)
            elif delta >= CHASE_DELTA:
                opening.append(index)
        previous = nearest
    return _keep_runs(closing, CHASE_MIN_MS), _keep_runs(opening, CHASE_MIN_MS)


def _encounter_seconds(indexes: list[int], features: list[dict[str, Any]], combat: list[int]) -> list[int]:
    combat_set = set(combat)
    chosen: list[int] = []
    previous = 0
    for index in indexes:
        current = features[index]["mobs"]
        if previous <= 0 < current:
            lookahead = index + (ENCOUNTER_LOOKAHEAD_MS // BUCKET_MS)
            if any(item in combat_set for item in range(index, lookahead + 1)):
                previous = current
                continue
            start = index - (ENCOUNTER_PAD_MS // BUCKET_MS)
            end = index + 2
            for cursor in indexes:
                if start <= cursor <= end:
                    chosen.append(cursor)
        previous = current
    return chosen


def _runs_at_least(indexes: list[int], features: list[dict[str, Any]], predicate, minimum_ms: int) -> list[int]:
    hit = [index for index in indexes if predicate(features[index])]
    return _keep_runs(hit, minimum_ms)


def _keep_runs(indexes: list[int], minimum_ms: int) -> list[int]:
    if not indexes:
        return []
    kept: list[int] = []
    run = [indexes[0]]
    for index in indexes[1:]:
        if index == run[-1] + 1:
            run.append(index)
        else:
            if len(run) * BUCKET_MS >= minimum_ms:
                kept.extend(run)
            run = [index]
    if len(run) * BUCKET_MS >= minimum_ms:
        kept.extend(run)
    return kept


def _labels_to_ranges(
    labels: list[str | None],
    span_of: list[int],
    span_bounds: list[tuple[int, int]],
    duration_ms: int,
) -> list[tuple[int, int, str, int]]:
    ranges: list[tuple[int, int, str, int]] = []
    cursor = 0
    while cursor < len(labels):
        if span_of[cursor] < 0:
            cursor += 1
            continue
        kind = labels[cursor] or "unknown"
        span = span_of[cursor]
        end = cursor + 1
        while end < len(labels) and labels[end] == kind and span_of[end] == span:
            end += 1
        bounds = span_bounds[span] if 0 <= span < len(span_bounds) else (0, duration_ms)
        start_ms = max(bounds[0], cursor * BUCKET_MS)
        end_ms = min(duration_ms, bounds[1], end * BUCKET_MS)
        if end_ms > start_ms:
            ranges.append((start_ms, end_ms, kind, span))
        cursor = end
    snapped: list[tuple[int, int, str, int]] = []
    for index, (start, end, kind, span) in enumerate(ranges):
        bounds = span_bounds[span]
        previous = ranges[index - 1] if index else None
        nxt = ranges[index + 1] if index + 1 < len(ranges) else None
        if previous is None or previous[3] != span:
            start = bounds[0]
        if nxt is None or nxt[3] != span:
            end = min(duration_ms, bounds[1])
        if end > start:
            snapped.append((start, end, kind, span))
    return snapped


def _merge_short(ranges: list[tuple[int, int, str, int]]) -> list[tuple[int, int, str, int]]:
    if len(ranges) < 2:
        return ranges
    changed = True
    current = list(ranges)
    while changed:
        changed = False
        merged: list[tuple[int, int, str, int]] = []
        index = 0
        while index < len(current):
            start, end, kind, span = current[index]
            if end - start < MIN_SEGMENT_MS and len(current) > 1:
                previous = merged[-1] if merged else None
                nxt = current[index + 1] if index + 1 < len(current) else None
                target = _merge_target(previous, nxt, span)
                if target == "previous" and previous is not None:
                    merged[-1] = (previous[0], end, previous[2], previous[3])
                    changed = True
                    index += 1
                    continue
                if target == "next" and nxt is not None and nxt[3] == span:
                    current[index + 1] = (start, nxt[1], nxt[2], nxt[3])
                    changed = True
                    index += 1
                    continue
            merged.append((start, end, kind, span))
            index += 1
        current = merged
    return current


def _merge_target(previous: tuple | None, nxt: tuple | None, span: int) -> str | None:
    prev_ok = previous is not None and previous[3] == span
    next_ok = nxt is not None and nxt[3] == span
    if prev_ok and next_ok:
        prev_len = previous[1] - previous[0]
        next_len = nxt[1] - nxt[0]
        return "previous" if prev_len >= next_len else "next"
    if prev_ok:
        return "previous"
    if next_ok:
        return "next"
    return None


def _split_long(
    ranges: list[tuple[int, int, str, int]],
    features: list[dict[str, Any]],
    duration_ms: int,
) -> list[tuple[int, int, str, int]]:
    output: list[tuple[int, int, str, int]] = []
    for start, end, kind, span in ranges:
        pending = [(start, end, kind, span)]
        while pending:
            piece = pending.pop(0)
            if piece[1] - piece[0] <= MAX_SEGMENT_MS:
                output.append(piece)
                continue
            cut = _quiet_cut(piece[0], piece[1], features, duration_ms)
            if cut is None or not (piece[0] + MIN_SEGMENT_MS <= cut <= piece[1] - MIN_SEGMENT_MS):
                output.append(piece)
                continue
            pending.append((cut, piece[1], kind, span))
            pending.insert(0, (piece[0], cut, kind, span))
    return output


def _quiet_cut(start: int, end: int, features: list[dict[str, Any]], duration_ms: int) -> int | None:
    best_score = None
    best_at = None
    first = (start + MIN_SEGMENT_MS) // BUCKET_MS
    last = (end - MIN_SEGMENT_MS) // BUCKET_MS
    for index in range(first, last):
        if index < 0 or index >= len(features):
            continue
        bucket = features[index]
        score = bucket["dmg"] * 5 + bucket["death"] * 8 + bucket["block"] + bucket["mobs"] + _speed(bucket)
        moment = min(duration_ms, (index + 1) * BUCKET_MS)
        if best_score is None or score < best_score:
            best_score = score
            best_at = moment
    return best_at


def _describe(world: World, start: int, end: int, kind: str, span: int) -> dict[str, Any]:
    if kind not in RULE_KINDS:
        kind = "unknown"
    items = _evidence_for(world, start, end, kind)
    if kind == "combat" and not any(item.get("kind") in {"damage_event", "hurt_animation", "death"} for item in items):
        kind = "unknown"
        items = _evidence_for(world, start, end, kind)
    lead, why, ambiguous = _choose_lead(world, start, end)
    return {
        "start_ms": start,
        "end_ms": end,
        "kind": kind,
        "label": KIND_LABEL[kind],
        "lead_player_uuid": lead,
        "evidence": {
            "ruleVersion": RULE_VERSION,
            "spanId": span,
            "items": items,
            "leadWhy": why,
            "leadAmbiguous": ambiguous,
            "thresholdsNote": "임계값은 초기 추정입니다. 구간은 잠정입니다.",
        },
    }


def _evidence_for(world: World, start: int, end: int, kind: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if kind == "combat":
        for event in world.events:
            if start <= event.t < end and event.kind in {"damage_event", "hurt_animation", "death"}:
                items.append({"ref": f"events.jsonl:{event.line}", "t": event.t, "kind": event.kind})
    elif kind == "build":
        for event in world.events:
            if start <= event.t < end and event.kind == "block_change":
                items.append({"ref": f"events.jsonl:{event.line}", "t": event.t, "kind": event.kind})
    elif kind in {"chase", "flee", "encounter"}:
        items.extend(_mob_evidence(world, start, end, kind))
    elif kind == "explore":
        sample = _first_sample(world, start, end)
        items.append(
            {
                "ref": "players.json",
                "t": sample.t if sample else start,
                "kind": "movement",
                "note": "이동이 있고, 전투·추격·건축·휴식 규칙에는 맞지 않습니다.",
            }
        )
    elif kind == "rest":
        sample = _first_sample(world, start, end)
        items.append(
            {
                "ref": "players.json",
                "t": sample.t if sample else start,
                "kind": "still",
                "note": "속도가 거의 0이고, 이 구간에 피격·사망·블록 변경이 없습니다.",
            }
        )
    else:
        items.append(
            {
                "ref": "tracks",
                "t": start,
                "kind": "position_gap" if _is_gap(world, start, end) else "unclassified",
                "note": "이 시간의 사건을 추출 데이터로 정하지 못했습니다. 없는 사건은 만들지 않았습니다.",
            }
        )
    return items[:80]


def _mob_evidence(world: World, start: int, end: int, kind: str) -> list[dict[str, Any]]:
    notes = {
        "chase": "가까운 몬스터와의 거리가 줄고 이동이 빠릅니다.",
        "flee": "가까운 몬스터와의 거리가 늘고 이동이 빠릅니다.",
        "encounter": "주변에 몬스터가 나타났고, 곧이어 전투 사건은 없습니다.",
    }
    items = []
    for entity_id, samples in world.tracks.items():
        info = world.entities.get(entity_id)
        if info is None or not info.hostile:
            continue
        for sample in samples:
            if start <= sample.t < end:
                items.append(
                    {
                        "ref": f"tracks.jsonl:{sample.line}",
                        "t": sample.t,
                        "kind": kind,
                        "entityId": entity_id,
                        "typeName": info.type_name,
                        "note": notes[kind],
                    }
                )
                break
    if not items:
        items.append({"ref": "tracks", "t": start, "kind": kind, "note": notes[kind]})
    return items


def _choose_lead(world: World, start: int, end: int) -> tuple[str | None, list[str], bool]:
    qualified: list[tuple[float, PlayerInfo, list[str]]] = []
    for player in world.players:
        if not player.uuid:
            continue
        ratio = _coverage_ratio(world, player.uuid, start, end)
        if ratio < LEAD_COVERAGE:
            continue
        damage, hurt, deaths, moved, proximity = _lead_parts(world, player, start, end)
        recorder_bonus = 1.0 if player.role == "recorder" else 0.0
        score = 4.0 * damage + 2.0 * hurt + 3.0 * deaths + 1.5 * proximity + 1.0 * moved + 0.5 * recorder_bonus
        why = [
            f"피해 관여 {damage}",
            f"피격 {hurt}",
            f"사망 {deaths}",
            f"이동 {moved:.1f}칸",
            f"커버리지 {ratio:.0%}",
        ]
        if player.role == "recorder":
            why.append("녹화한 사람 보너스")
        qualified.append((score, player, why))
    if not qualified:
        return None, ["이 구간의 70% 이상 위치가 있는 플레이어가 없어 리드를 정하지 않았습니다."], False
    qualified.sort(key=lambda item: item[0], reverse=True)
    best_score, best, why = qualified[0]
    ambiguous = False
    if len(qualified) > 1:
        second = qualified[1][0]
        if best_score <= 0 or (best_score - second) < LEAD_TIE * best_score:
            ambiguous = True
            recorder = next((item for item in qualified if item[1].role == "recorder"), None)
            if recorder is not None:
                best_score, best, why = recorder
                why = list(why) + ["점수 차이가 10% 미만이라 녹화한 사람을 골랐습니다."]
    why = list(why) + [f"점수 {best_score:.1f}"]
    return best.uuid, why, ambiguous


def _lead_parts(world: World, player: PlayerInfo, start: int, end: int) -> tuple[int, int, int, float, float]:
    damage = hurt = deaths = 0
    points: list[Sample] = []
    for event in world.events:
        if not (start <= event.t < end):
            continue
        entity = player.entity_id
        if event.kind == "damage_event" and entity is not None:
            involved = event.entity_id == entity
            involved = involved or (event.cause_entity_id is not None and event.cause_entity_id == entity)
            involved = involved or (event.direct_entity_id is not None and event.direct_entity_id == entity)
            if involved:
                damage += 1
        elif event.kind == "hurt_animation" and entity is not None and event.entity_id == entity:
            hurt += 1
        elif event.kind == "death" and entity is not None and event.player_id == entity:
            deaths += 1
        if event.kind in {"damage_event", "hurt_animation", "death"}:
            sample = _sample_at(player.samples, event.t)
            if sample is not None:
                points.append(sample)
    moved = 0.0
    previous = None
    for sample in player.samples:
        if not (start <= sample.t < end):
            continue
        if previous is not None:
            moved += _distance(previous, sample)
        previous = sample
    if not points:
        proximity = 0.0
    else:
        centroid = (
            sum(sample.x for sample in points) / len(points),
            sum(sample.y for sample in points) / len(points),
            sum(sample.z for sample in points) / len(points),
        )
        distances = []
        for sample in player.samples:
            if start <= sample.t < end:
                distances.append(math.dist((sample.x, sample.y, sample.z), centroid))
        mean = sum(distances) / len(distances) if distances else 0.0
        proximity = 1.0 / (1.0 + mean)
    return damage, hurt, deaths, moved, proximity


def _coverage_ratio(world: World, uuid: str, start: int, end: int) -> float:
    player = next((item for item in world.players if item.uuid == uuid), None)
    if player is None or end <= start:
        return 0.0
    spans = position_spans([{"t": sample.t} for sample in player.samples])
    covered = 0
    for span in spans:
        left = max(start, int(span["startMs"]))
        right = min(end, int(span["endMs"]))
        if right > left:
            covered += right - left
    return covered / (end - start)


def _clip_to_free(
    segments: list[dict[str, Any]],
    locked: list[dict[str, Any]],
    duration_ms: int,
) -> list[dict[str, Any]]:
    free = _free_intervals(locked, duration_ms)
    pieces: list[dict[str, Any]] = []
    for segment in segments:
        for start, end in free:
            left = max(segment["start_ms"], start)
            right = min(segment["end_ms"], end)
            if right - left < 1000:
                continue
            pieces.append({**segment, "start_ms": left, "end_ms": right})
    return pieces


def _free_intervals(locked: list[dict[str, Any]], duration_ms: int) -> list[tuple[int, int]]:
    cursor = 0
    free: list[tuple[int, int]] = []
    for row in sorted(locked, key=lambda item: int(item["start_ms"])):
        start = max(0, int(row["start_ms"]))
        end = min(duration_ms, int(row["end_ms"]))
        if start > cursor:
            free.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < duration_ms:
        free.append((cursor, duration_ms))
    return free


def _unique_label(label: str, used: set[str]) -> str:
    if label not in used:
        return label
    number = 2
    while f"{label} {number}" in used:
        number += 1
    return f"{label} {number}"


def _players(path: Path) -> list[PlayerInfo]:
    if not path.is_file():
        return []
    document = json.loads(path.read_text(encoding="utf-8"))
    players = []
    for raw in document.get("players") or []:
        samples = []
        for sample in raw.get("positionSamples") or []:
            try:
                moment = int(sample.get("t") or 0)
            except (TypeError, ValueError):
                continue
            if moment <= 0 or sample.get("x") is None:
                continue
            samples.append(Sample(moment, float(sample["x"]), float(sample["y"]), float(sample["z"]), 0))
        samples.sort(key=lambda item: item.t)
        players.append(
            PlayerInfo(
                uuid=str(raw.get("uuid") or ""),
                name=raw.get("name"),
                entity_id=raw.get("entityId") if isinstance(raw.get("entityId"), int) else None,
                role=str(raw.get("role") or "other"),
                samples=samples,
            )
        )
    return players


def _events(path: Path) -> list[GameEvent]:
    events = []
    if not path.is_file():
        return events
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            continue
        try:
            moment = int(raw.get("t") or 0)
        except (TypeError, ValueError):
            continue
        events.append(
            GameEvent(
                t=moment,
                kind=str(raw.get("kind") or ""),
                line=line_number,
                entity_id=_optional_int(raw.get("entityId")),
                player_id=_optional_int(raw.get("playerId")),
                cause_entity_id=_optional_cause(raw.get("sourceCauseEntityId")),
                direct_entity_id=_optional_cause(raw.get("sourceDirectEntityId")),
            )
        )
    return events


def _entities(path: Path, player_ids: set[int]) -> dict[int, EntityInfo]:
    found: dict[int, EntityInfo] = {}
    hostile_names = _hostile_names()
    if not path.is_file():
        return found
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            continue
        entity_id = raw.get("id")
        if not isinstance(entity_id, int) or entity_id in player_ids:
            continue
        type_name = raw.get("typeName") if isinstance(raw.get("typeName"), str) else None
        source = raw.get("typeNameSource") if isinstance(raw.get("typeNameSource"), str) else None
        hostile = False
        if type_name and type_name in hostile_names:
            hostile = True
        elif source == "unnamed":
            hostile = True
        found[entity_id] = EntityInfo(entity_id, type_name, source, hostile)
    return found


def _tracks(path: Path) -> dict[int, list[Sample]]:
    grouped: dict[int, list[Sample]] = {}
    if not path.is_file():
        return grouped
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            continue
        entity_id = raw.get("entityId")
        if not isinstance(entity_id, int) or raw.get("x") is None:
            continue
        try:
            moment = int(raw.get("t") or 0)
        except (TypeError, ValueError):
            continue
        if moment <= 0:
            continue
        grouped.setdefault(entity_id, []).append(
            Sample(moment, float(raw["x"]), float(raw["y"]), float(raw["z"]), line_number)
        )
    for samples in grouped.values():
        samples.sort(key=lambda item: item.t)
    return grouped


@lru_cache(maxsize=1)
def _hostile_names() -> set[str]:
    path = repo_root() / "extractor" / "data" / "entities.json"
    if not path.is_file():
        return set()
    names = set()
    for item in json.loads(path.read_text(encoding="utf-8")):
        if item.get("category") == "Hostile mobs" and item.get("type") in HOSTILE_TYPES and item.get("name"):
            names.add(item["name"])
    return names


def _recorder(world: World) -> PlayerInfo | None:
    for player in world.players:
        if player.role == "recorder":
            return player
    return world.players[0] if world.players else None


def _sample_index(samples: list[Sample]) -> dict[int, Sample]:
    indexed: dict[int, Sample] = {}
    for sample in samples:
        indexed[sample.t // BUCKET_MS] = sample
    return indexed


def _sample_at(samples: list[Sample], moment: int) -> Sample | None:
    chosen = None
    for sample in samples:
        if sample.t <= moment:
            chosen = sample
        else:
            break
    return chosen


def _first_sample(world: World, start: int, end: int) -> Sample | None:
    recorder = _recorder(world)
    if recorder is None:
        return None
    for sample in recorder.samples:
        if start <= sample.t < end:
            return sample
    return None


def _distance(left: Sample, right: Sample) -> float:
    return math.dist((left.x, left.y, left.z), (right.x, right.y, right.z))


def _speed(bucket: dict[str, Any]) -> float:
    speed = bucket.get("speed")
    return float(speed) if isinstance(speed, (int, float)) else 0.0


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _optional_cause(value: Any) -> int | None:
    number = _optional_int(value)
    if number is None or number < 0:
        return None
    return number

