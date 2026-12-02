"""Follow-cam path and the .mcpr copy that carries it."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

from cinematic_director.analysis_camera import (
    CAMERA_EYE,
    build_analysis_timeline,
    count_cuts,
    validate_timelines,
)
from cinematic_director.analysis_mcpr import write_analysis_mcpr
from cinematic_director.db import new_id
from cinematic_director.timeline import ensure_default_section
from tests.conftest import wait_job
from tests.replay_factory import SAMPLE_METADATA, write_mcpr

RECORDER = "68f1d16f-498b-493a-9611-fb4e04d223b2"


def test_camera_sits_behind_and_above_the_recorder():
    timeline = build_analysis_timeline(
        [{"t": 1000, "x": 10, "y": 64, "z": 20, "yaw": 0, "headYaw": 0}],
        duration_ms=2000,
        distance=5,
        height=2.5,
        interval_ms=1000,
    )
    assert validate_timelines(timeline) == []
    time_path, camera = timeline[""]
    assert time_path["keyframes"] == [
        {"time": 0, "properties": {"timestamp": 0}},
        {"time": 2000, "properties": {"timestamp": 2000}},
    ]
    assert time_path["interpolators"] == [{"type": "linear", "properties": ["timestamp"]}]
    assert camera["interpolators"][0]["type"] == {"type": "catmull-rom-spline", "alpha": 0.5}
    pose = camera["keyframes"][0]["properties"]
    x, y, z = pose["camera:position"]
    yaw, pitch, roll = pose["camera:rotation"]
    assert abs(x - 10) < 1e-6
    assert abs(z - (20 - 5)) < 1e-6
    assert abs(y - (64 + 2.5 - CAMERA_EYE)) < 1e-6
    assert abs(yaw) < 1e-6
    assert pitch > 0
    assert roll == 0
    assert camera["keyframes"][-1]["time"] == 2000


def test_a_gap_holds_the_camera_instead_of_flying_across():
    timeline = build_analysis_timeline(
        [
            {"t": 1000, "x": 0, "y": 64, "z": 0, "headYaw": 0},
            {"t": 8000, "x": 100, "y": 64, "z": 0, "headYaw": 0},
        ],
        duration_ms=9000,
        distance=5,
        height=2.5,
        interval_ms=1000,
    )
    frames = timeline[""][1]["keyframes"]
    by_time = {frame["time"]: frame["properties"]["camera:position"] for frame in frames}
    assert by_time[1000][0] == by_time[7999][0]
    assert abs(by_time[1000][2] - (0 - 5)) < 1e-6
    assert abs(by_time[8000][0] - 100) < 1e-6
    assert 7999 in by_time and 8000 in by_time
    assert count_cuts(
        [
            {"t": 1000, "x": 0, "y": 64, "z": 0, "headYaw": 0},
            {"t": 8000, "x": 100, "y": 64, "z": 0, "headYaw": 0},
        ],
        [],
        9000,
    ) == 1


def test_a_teleport_or_death_is_a_one_millisecond_jump():
    teleported = build_analysis_timeline(
        [
            {"t": 1000, "x": 0, "y": 64, "z": 0, "headYaw": 0},
            {"t": 1100, "x": 80, "y": 64, "z": 0, "headYaw": 0},
        ],
        duration_ms=2000,
        distance=5,
        height=2.5,
        interval_ms=1000,
    )
    times = [frame["time"] for frame in teleported[""][1]["keyframes"]]
    assert 1099 in times and 1100 in times
    positions = {frame["time"]: frame["properties"]["camera:position"] for frame in teleported[""][1]["keyframes"]}
    assert abs(positions[1099][0] - positions[1000][0]) < 1e-6
    assert abs(positions[1100][0] - 80) < 1e-6

    died = build_analysis_timeline(
        [
            {"t": 1000, "x": 0, "y": 64, "z": 0, "headYaw": 0},
            {"t": 2000, "x": 2, "y": 64, "z": 0, "headYaw": 0},
        ],
        duration_ms=3000,
        distance=5,
        height=2.5,
        interval_ms=1000,
        death_times_ms=[1500],
    )
    died_at = {frame["time"]: frame["properties"]["camera:position"] for frame in died[""][1]["keyframes"]}
    assert abs(died_at[1999][0] - died_at[1000][0]) < 1e-6
    assert abs(died_at[2000][0] - 2) < 1e-6


def test_written_mcpr_keeps_every_other_entry_and_the_source_hash(tmp_path: Path):
    source = _mcpr(tmp_path / "take.mcpr")
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    readme_before = zipfile.ZipFile(source).read("readme.txt")
    timeline = build_analysis_timeline(
        [{"t": 500, "x": 1, "y": 64, "z": 2, "headYaw": 90}],
        duration_ms=9809,
        distance=5,
        height=2.5,
        interval_ms=1000,
    )
    dest = tmp_path / "take_analysis_follow.mcpr"
    write_analysis_mcpr(source, dest, timeline)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    with zipfile.ZipFile(dest) as archive:
        assert archive.read("readme.txt") == readme_before
        assert archive.read("recording.tmcpr") == b"not-packets"
        document = json.loads(archive.read("timelines.json").decode("utf-8"))
    assert validate_timelines(document) == []
    assert document[""][0]["keyframes"][-1]["properties"]["timestamp"] == 9809
    _assert_skill_accepts(document)


def test_api_builds_a_downloadable_copy_without_touching_the_import(client, tmp_path: Path):
    source = _mcpr(tmp_path / "clip.mcpr")
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    project = client.post("/api/projects", json={"name": "분석 렌더"}).json()
    imported = wait_job(
        client,
        client.post(f"/api/projects/{project['id']}/replays", json={"source_path": str(source)}).json()["id"],
    )
    assert imported["status"] == "succeeded", imported
    replay = client.get(f"/api/projects/{project['id']}/replays").json()[0]
    _seed(client, project["id"], replay["id"])
    started = client.post(
        f"/api/projects/{project['id']}/analysis-replays",
        json={"replay_id": replay["id"], "distance": 5, "height": 2.5, "interval_ms": 1000},
    )
    assert started.status_code == 202, started.text
    finished = wait_job(client, started.json()["id"], timeout=20)
    assert finished["status"] == "succeeded", finished
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    assert hashlib.sha256(Path(replay["copy_path"]).read_bytes()).hexdigest() == replay["sha256"]
    listed = client.get(f"/api/projects/{project['id']}/analysis-replays").json()
    assert listed[0]["filename"].endswith("_analysis_follow.mcpr")
    assert listed[0]["summary"]["timeMapping"] == {"offsetMs": 0, "speed": 1, "method": "default"}
    downloaded = client.get(listed[0]["downloadUrl"])
    assert downloaded.status_code == 200
    assert downloaded.content[:2] == b"PK"
    with zipfile.ZipFile(Path(replay["copy_path"])) as original:
        assert "timelines.json" not in original.namelist()


def _mcpr(path: Path) -> Path:
    write_mcpr(path, metadata=dict(SAMPLE_METADATA))
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("recording.tmcpr", b"not-packets")
    return path


def _seed(client, project_id: str, replay_id: str) -> None:
    project = client.get(f"/api/projects/{project_id}").json()
    folder = Path(project["workspace_dir"]) / "extractions" / "fake-1"
    folder.mkdir(parents=True)
    (folder / "players.json").write_text(
        json.dumps(
            {
                "players": [
                    {
                        "role": "recorder",
                        "name": "sune5",
                        "uuid": RECORDER,
                        "entityId": 157,
                        "positionSamples": [
                            {"t": 200, "x": 0, "y": 64, "z": 0, "yaw": 0, "headYaw": 0},
                            {"t": 1200, "x": 4, "y": 64, "z": 0, "yaw": 0, "headYaw": 0},
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (folder / "events.jsonl").write_text(
        json.dumps({"t": 5000, "kind": "death", "playerId": 157, "source": "player_combat_kill"}) + "\n",
        encoding="utf-8",
    )
    summary = {
        "timeModel": {"durationMs": 9809},
        "players": [
            {
                "role": "recorder",
                "name": "sune5",
                "uuid": RECORDER,
                "entityId": 157,
                "positionSpans": [{"startMs": 200, "endMs": 1200, "sampleCount": 2, "grouping": "test", "gapMs": 2000}],
            }
        ],
        "recorder": {"name": "sune5", "uuid": RECORDER, "entityId": 157},
    }
    client.app.state.db.extraction_insert(new_id(), project_id, replay_id, None, "abc", "1", str(folder), summary)
    ensure_default_section(client.app.state.db, project_id, replay_id, summary)


def _assert_skill_accepts(document: dict) -> None:
    skill = Path("/tmp/replay-cinematic-director/replay-cinematic-director/scripts")
    if not skill.is_dir():
        return
    import sys

    sys.path.insert(0, str(skill))
    from rmc.mcpr import validate_timelines as skill_validate

    assert skill_validate(document) == []
