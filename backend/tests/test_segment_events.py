import json
from pathlib import Path

from cinematic_director.segment_events import RULE_KINDS, load_world, segment_world

RECORDER = "68f1d16f-498b-493a-9611-fb4e04d223b2"


def _write(folder: Path, *, duration: int, players: list, events: list, entities: list, tracks: list) -> None:
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(
        json.dumps({"timeModel": {"durationMs": duration}, "meta": {"durationMs": duration}}),
        encoding="utf-8",
    )
    (folder / "players.json").write_text(json.dumps({"players": players}), encoding="utf-8")
    (folder / "events.jsonl").write_text("".join(json.dumps(item) + "\n" for item in events), encoding="utf-8")
    (folder / "entities.jsonl").write_text("".join(json.dumps(item) + "\n" for item in entities), encoding="utf-8")
    (folder / "tracks.jsonl").write_text("".join(json.dumps(item) + "\n" for item in tracks), encoding="utf-8")


def _recorder(samples: list[dict]) -> dict:
    return {
        "role": "recorder",
        "name": "sune5",
        "uuid": RECORDER,
        "entityId": 157,
        "positionSamples": samples,
    }


def _still(duration: int, step: int = 500) -> list[dict]:
    return [{"t": t, "x": 0, "y": 64, "z": 0} for t in range(step, duration, step)]


def test_combat_uses_real_hits_and_does_not_invent_pickup(tmp_path: Path):
    events = [
        {"t": 10000, "kind": "damage_event", "entityId": 157, "sourceCauseEntityId": 30},
        {"t": 12000, "kind": "hurt_animation", "entityId": 157},
    ]
    folder = tmp_path / "extract"
    _write(folder, duration=20000, players=[_recorder(_still(20000))], events=events, entities=[], tracks=[])
    segments = segment_world(load_world(folder))
    kinds = {item["kind"] for item in segments}
    assert kinds <= set(RULE_KINDS)
    assert "pickup" not in kinds
    assert "interaction" not in kinds
    combat = [item for item in segments if item["kind"] == "combat"]
    assert len(combat) == 1
    assert combat[0]["start_ms"] <= 10000 < combat[0]["end_ms"]
    assert combat[0]["start_ms"] <= 12000 < combat[0]["end_ms"]
    refs = {item["ref"] for item in combat[0]["evidence"]["items"]}
    assert "events.jsonl:1" in refs
    assert "events.jsonl:2" in refs
    assert combat[0]["evidence"]["ruleVersion"]
    assert combat[0]["lead_player_uuid"] == RECORDER


def test_one_hit_without_death_is_not_combat(tmp_path: Path):
    folder = tmp_path / "extract"
    _write(
        folder,
        duration=20000,
        players=[_recorder(_still(20000))],
        events=[{"t": 10000, "kind": "hurt_animation", "entityId": 157}],
        entities=[],
        tracks=[],
    )
    kinds = {item["kind"] for item in segment_world(load_world(folder))}
    assert "combat" not in kinds


def test_death_is_a_hard_boundary(tmp_path: Path):
    folder = tmp_path / "extract"
    _write(
        folder,
        duration=20000,
        players=[_recorder(_still(20000))],
        events=[{"t": 10000, "kind": "death", "playerId": 157, "source": "player_combat_kill"}],
        entities=[],
        tracks=[],
    )
    segments = segment_world(load_world(folder))
    cut = 11000
    assert not any(item["start_ms"] < cut < item["end_ms"] for item in segments)
    assert any(item["kind"] == "combat" and item["end_ms"] <= cut and item["start_ms"] <= 10000 for item in segments)


def test_long_position_gap_is_unknown_not_a_made_up_event(tmp_path: Path):
    folder = tmp_path / "extract"
    _write(
        folder,
        duration=20000,
        players=[_recorder([{"t": 1000, "x": 0, "y": 64, "z": 0}, {"t": 16000, "x": 3, "y": 64, "z": 0}])],
        events=[],
        entities=[],
        tracks=[],
    )
    segments = segment_world(load_world(folder))
    gap = [item for item in segments if item["start_ms"] >= 1000 and item["end_ms"] <= 16000 and item["kind"] == "unknown"]
    assert gap
    assert any("만들지 않았습니다" in (item.get("note") or "") or item.get("kind") == "position_gap" for item in gap[0]["evidence"]["items"])


def test_chase_needs_a_real_monster_and_closing_distance(tmp_path: Path):
    samples = [{"t": t, "x": t / 1000 * 6, "y": 64, "z": 0} for t in range(500, 8000, 500)]
    tracks = [{"entityId": 30, "t": t, "x": 50, "y": 64, "z": 0, "kind": "position"} for t in range(500, 8000, 500)]
    folder = tmp_path / "extract"
    _write(
        folder,
        duration=8000,
        players=[_recorder(samples)],
        events=[],
        entities=[{"id": 30, "typeName": "zombie", "typeNameSource": "minecraft-data"}],
        tracks=tracks,
    )
    kinds = {item["kind"] for item in segment_world(load_world(folder))}
    assert "chase" in kinds
    assert "pickup" not in kinds


def test_cow_nearby_is_not_a_monster_encounter(tmp_path: Path):
    samples = _still(8000)
    tracks = [{"entityId": 40, "t": t, "x": 2, "y": 64, "z": 0, "kind": "position"} for t in range(500, 8000, 500)]
    folder = tmp_path / "extract"
    _write(
        folder,
        duration=8000,
        players=[_recorder(samples)],
        events=[],
        entities=[{"id": 40, "typeName": "cow", "typeNameSource": "minecraft-data"}],
        tracks=tracks,
    )
    kinds = {item["kind"] for item in segment_world(load_world(folder))}
    assert "encounter" not in kinds


def test_long_stillness_splits_near_ninety_seconds(tmp_path: Path):
    duration = 100_000
    folder = tmp_path / "extract"
    _write(folder, duration=duration, players=[_recorder(_still(duration))], events=[], entities=[], tracks=[])
    segments = segment_world(load_world(folder))
    assert segments
    assert all(item["end_ms"] - item["start_ms"] <= 90_000 for item in segments)
    assert sum(item["end_ms"] - item["start_ms"] for item in segments) == duration
