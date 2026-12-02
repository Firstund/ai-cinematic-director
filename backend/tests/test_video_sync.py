"""Import an MP4, sample frames, resume, and look up the same replay time."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from cinematic_director.db import new_id
from cinematic_director.timeline import ensure_default_section
from tests.conftest import wait_job
from tests.replay_factory import write_mcpr
from tests.video_factory import write_test_video

RECORDER = "68f1d16f-498b-493a-9611-fb4e04d223b2"


@pytest.fixture(scope="module")
def analysis_mp4(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("video")
    return write_test_video(
        folder / "analysis.mp4",
        duration=4,
        fps=10,
        size="320x180",
        metadata={"replay_start_ms": "9999", "comment": "not a replay offset"},
    )


def test_import_does_not_change_the_original_and_shows_the_probe(client, analysis_mp4: Path):
    before = _stamp(analysis_mp4)
    project = client.post("/api/projects", json={"name": "영상"}).json()
    started = client.post(
        f"/api/projects/{project['id']}/videos",
        json={"source_path": str(analysis_mp4)},
    )
    assert started.status_code == 202
    job = wait_job(client, started.json()["id"], timeout=30)
    assert job["status"] == "succeeded", job
    assert _stamp(analysis_mp4) == before
    videos = client.get(f"/api/projects/{project['id']}/videos").json()
    assert len(videos) == 1
    video = videos[0]
    probe = video["probe"]
    assert probe["width"] == 320
    assert probe["height"] == 180
    assert probe["durationMs"] >= 3900
    assert probe["fps"] == pytest.approx(10, abs=0.1)
    assert probe["renderMetadata"] is None
    assert probe["formatTags"].get("comment") == "not a replay offset"
    assert video["mapping"]["offsetMs"] == 0
    assert video["mapping"]["speed"] == 1
    assert video["mapping"]["notReplayModFormat"] is True
    assert video["copyPath"] != str(analysis_mp4)
    media = client.get(f"/api/projects/{project['id']}/videos/{video['id']}/media")
    assert media.status_code == 200
    assert media.content[:8] == analysis_mp4.read_bytes()[:8]


def test_frame_job_resumes_without_extracting_finished_frames(client, tmp_path, analysis_mp4: Path, monkeypatch):
    project = client.post("/api/projects", json={"name": "재개"}).json()
    imported = wait_job(
        client,
        client.post(f"/api/projects/{project['id']}/videos", json={"source_path": str(analysis_mp4)}).json()["id"],
        timeout=30,
    )
    assert imported["status"] == "succeeded", imported
    video_id = imported["result"]["video_id"]
    trace = tmp_path / "frames.txt"
    monkeypatch.setenv("CINEMATIC_FRAME_TRACE", str(trace))
    monkeypatch.setenv("CINEMATIC_FRAME_STOP_AFTER", "2")
    started = client.post(
        f"/api/projects/{project['id']}/videos/{video_id}/frames",
        json={"interval_ms": 500, "max_width": 320, "max_height": 180},
    )
    cancelled = wait_job(client, started.json()["id"], timeout=30)
    assert cancelled["status"] == "cancelled", cancelled
    first = trace.read_text(encoding="utf-8").splitlines()
    assert first == ["0", "500"]
    frames = Path(client.get(f"/api/projects/{project['id']}").json()["workspace_dir"]) / "videos" / video_id / "frames"
    stamps = {name: (frames / name).stat().st_mtime_ns for name in ("f_000000.jpg", "f_000001.jpg")}

    monkeypatch.delenv("CINEMATIC_FRAME_STOP_AFTER")
    resumed = client.post(f"/api/jobs/{cancelled['id']}/resume")
    assert resumed.status_code == 200
    finished = wait_job(client, cancelled["id"], timeout=30)
    assert finished["status"] == "succeeded", finished
    extracted = trace.read_text(encoding="utf-8").splitlines()
    assert extracted[:2] == ["0", "500"]
    assert extracted.count("0") == 1
    assert extracted.count("500") == 1
    assert len(extracted) >= 8
    assert all(int(item) % 500 == 0 for item in extracted)
    for name, stamp in stamps.items():
        assert (frames / name).stat().st_mtime_ns == stamp
    manifest = client.get(f"/api/projects/{project['id']}/videos/{video_id}/frames").json()
    assert manifest["complete"] is True
    assert manifest["format"] == "ai-cinematic-director.frames"
    assert manifest["chunking"]["framesPerChunk"] == 8
    assert manifest["chunking"]["phase0"]["inputTokens"] == 970
    assert manifest["frames"][0]["videoTimeMs"] == 0
    assert manifest["frames"][0]["replayTimeMs"] == 0
    assert manifest["frames"][1]["videoTimeMs"] == 500
    picture = client.get(f"/api/projects/{project['id']}/videos/{video_id}/frames/f_000000.jpg")
    assert picture.status_code == 200
    assert picture.content[:3] == b"\xff\xd8\xff"
    monkeypatch.delenv("CINEMATIC_FRAME_TRACE", raising=False)


def test_sync_lookup_uses_the_mapping_and_the_lead_position(client, tmp_path, analysis_mp4: Path):
    project = client.post("/api/projects", json={"name": "동기화"}).json()
    replay_job = wait_job(
        client,
        client.post(
            f"/api/projects/{project['id']}/replays",
            json={"source_path": str(write_mcpr(tmp_path / "take.mcpr"))},
        ).json()["id"],
        timeout=20,
    )
    assert replay_job["status"] == "succeeded", replay_job
    replay_id = client.get(f"/api/projects/{project['id']}/replays").json()[0]["id"]
    video_job = wait_job(
        client,
        client.post(
            f"/api/projects/{project['id']}/videos",
            json={"source_path": str(analysis_mp4), "replay_id": replay_id},
        ).json()["id"],
        timeout=30,
    )
    assert video_job["status"] == "succeeded", video_job
    video_id = video_job["result"]["video_id"]
    sampled = wait_job(
        client,
        client.post(
            f"/api/projects/{project['id']}/videos/{video_id}/frames",
            json={"interval_ms": 500, "max_width": 320, "max_height": 180},
        ).json()["id"],
        timeout=30,
    )
    assert sampled["status"] == "succeeded", sampled
    _seed_extraction(client, project["id"], replay_id)

    same = client.get(
        f"/api/projects/{project['id']}/sync",
        params={"video_id": video_id, "video_time_ms": 1500},
    )
    assert same.status_code == 200, same.text
    body = same.json()
    assert body["videoTimeMs"] == 1500
    assert body["replayTimeMs"] == 1500
    assert body["position"]["t"] == 1000
    assert body["position"]["x"] == 5
    assert body["lead"]["name"] == "sune5"
    assert body["lead"]["entityId"] == 157
    assert body["frame"]["videoTimeMs"] == 1500
    kinds = {item["kind"] for item in body["events"]}
    assert "health" in kinds
    assert "hurt_animation" in kinds
    assert "death" not in kinds
    assert body["section"]["label"] == "전체"
    assert body["sectionEventCounts"]["health"] == 1

    shifted = client.put(
        f"/api/projects/{project['id']}/videos/{video_id}/mapping",
        json={"points": [{"video_ms": 0, "replay_ms": 1000}, {"video_ms": 2000, "replay_ms": 5000}]},
    )
    assert shifted.status_code == 200, shifted.text
    assert shifted.json()["method"] == "two_point"
    assert shifted.json()["speed"] == 2
    assert shifted.json()["offsetMs"] == 1000

    later = client.get(
        f"/api/projects/{project['id']}/sync",
        params={"video_id": video_id, "video_time_ms": 1000},
    ).json()
    assert later["replayTimeMs"] == 3000
    assert later["position"]["t"] == 3000
    assert later["position"]["x"] == 9
    manifest = client.get(f"/api/projects/{project['id']}/videos/{video_id}/frames").json()
    assert manifest["frames"][2]["videoTimeMs"] == 1000
    assert manifest["frames"][2]["replayTimeMs"] == 3000

    by_replay = client.get(
        f"/api/projects/{project['id']}/sync",
        params={"video_id": video_id, "replay_time_ms": 3000},
    ).json()
    assert by_replay["videoTimeMs"] == 1000
    both = client.get(
        f"/api/projects/{project['id']}/sync",
        params={"video_id": video_id, "video_time_ms": 1, "replay_time_ms": 2},
    )
    assert both.status_code == 400


def test_help_lists_video_commands(capsys):
    from cinematic_director.cli import main

    with pytest.raises(SystemExit) as caught:
        main(["--help"])
    assert caught.value.code == 0
    text = capsys.readouterr().out
    assert "videos" in text
    assert "frames" in text
    assert "sync" in text
    assert "analysis-replay" in text


def _seed_extraction(client, project_id: str, replay_id: str) -> None:
    project = client.get(f"/api/projects/{project_id}").json()
    folder = Path(project["workspace_dir"]) / "extractions" / "fake-1"
    folder.mkdir(parents=True)
    players = {
        "players": [
            {
                "role": "recorder",
                "name": "sune5",
                "uuid": RECORDER,
                "entityId": 157,
                "positionSamples": [
                    {"t": 200, "x": 1, "y": 64, "z": 0, "yaw": 0, "pitch": 0, "headYaw": 0, "source": "test"},
                    {"t": 1000, "x": 5, "y": 64, "z": 1, "yaw": 10, "pitch": 0, "headYaw": 10, "source": "test"},
                    {"t": 3000, "x": 9, "y": 65, "z": 2, "yaw": 20, "pitch": 0, "headYaw": 20, "source": "test"},
                ],
            }
        ]
    }
    (folder / "players.json").write_text(json.dumps(players), encoding="utf-8")
    events = [
        {"t": 1500, "kind": "health", "health": 14.0, "food": 18, "source": "set_health", "subject": "recorder"},
        {"t": 1600, "kind": "hurt_animation", "entityId": 157, "yaw": 10, "source": "hurt_animation"},
        {"t": 5000, "kind": "death", "playerId": 157, "source": "player_combat_kill"},
    ]
    (folder / "events.jsonl").write_text("".join(json.dumps(item) + "\n" for item in events), encoding="utf-8")
    summary = {
        "timeModel": {"durationMs": 4000},
        "players": [
            {
                "role": "recorder",
                "name": "sune5",
                "uuid": RECORDER,
                "entityId": 157,
                "positionSpans": [{"startMs": 200, "endMs": 3000, "sampleCount": 3, "grouping": "test", "gapMs": 2000}],
            }
        ],
        "recorder": {"name": "sune5", "uuid": RECORDER, "entityId": 157},
    }
    db = client.app.state.db
    db.extraction_insert(new_id(), project_id, replay_id, None, "abc", "1", str(folder), summary)
    ensure_default_section(db, project_id, replay_id, summary)


def _stamp(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return path.stat().st_mtime_ns, digest
