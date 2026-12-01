import os
from pathlib import Path

import pytest

from tests.conftest import wait_job
from tests.replay_factory import write_mcpr

FAKE = Path(__file__).resolve().parent / "fake_extract.py"
RECORDER = "68f1d16f-498b-493a-9611-fb4e04d223b2"
OTHER = "11111111-1111-1111-1111-111111111111"


@pytest.fixture
def fake_extractor(monkeypatch):
    monkeypatch.setenv("CINEMATIC_EXTRACT_COMMAND", str(FAKE))


def _import(client, tmp_path):
    source = write_mcpr(tmp_path / "world" / "clip.mcpr")
    before = source.read_bytes()
    project = client.post("/api/projects", json={"name": "추출"}).json()
    started = client.post(f"/api/projects/{project['id']}/replays", json={"source_path": str(source)})
    job = wait_job(client, started.json()["id"])
    assert job["status"] == "succeeded", job
    replay = client.get(f"/api/projects/{project['id']}/replays").json()[0]
    return project, replay, source, before


def test_extract_caches_and_leaves_the_original_alone(client, tmp_path, fake_extractor, monkeypatch):
    project, replay, source, before = _import(client, tmp_path)
    trace = tmp_path / "trace.txt"
    monkeypatch.setenv("CINEMATIC_EXTRACT_TRACE", str(trace))
    os.chmod(source, 0o444)
    try:
        started = client.post(
            f"/api/projects/{project['id']}/jobs",
            json={"type": "replaystudio_extract", "payload": {"replay_id": replay["id"]}},
        )
        job = wait_job(client, started.json()["id"], timeout=8)
        assert job["status"] == "succeeded", job
        assert [item["step_name"] for item in job["checkpoints"]] == ["resolve_copy", "run_extract", "save_index"]
        assert job["result"]["recorderName"] == "sune5"
        assert job["result"]["recorderEntityId"] == 157
        assert job["result"]["cached"] is False
        assert Path(trace.read_text(encoding="utf-8").strip()) == Path(replay["copy_path"]).resolve()
        assert source.read_bytes() == before

        client.post(f"/api/jobs/{job['id']}/retry")
        again = wait_job(client, job["id"], timeout=8)
        assert again["status"] == "succeeded", again
        assert again["result"]["cached"] is True
        assert trace.read_text(encoding="utf-8").count("\n") == 1
    finally:
        os.chmod(source, 0o644)

    players = client.get(f"/api/projects/{project['id']}/players").json()
    by_uuid = {item["uuid"]: item for item in players["players"]}
    assert by_uuid[RECORDER]["name"] == "sune5"
    assert by_uuid[RECORDER]["entityId"] == 157
    assert by_uuid[RECORDER]["role"] == "recorder"
    assert by_uuid[RECORDER]["positionSpans"][0]["startMs"] == 500
    assert by_uuid[OTHER]["positionSpans"] == []
    assert by_uuid[OTHER]["initialState"]["hasPosition"] is False
    assert players["timeModel"]["t0IsInitialState"] is True


def test_failed_extract_resumes_without_reading_twice_after_success(client, tmp_path, fake_extractor, monkeypatch):
    project, replay, _source, _before = _import(client, tmp_path)
    fail = tmp_path / "fail"
    fail.write_text("no", encoding="utf-8")
    trace = tmp_path / "trace.txt"
    monkeypatch.setenv("CINEMATIC_EXTRACT_FAIL_FILE", str(fail))
    monkeypatch.setenv("CINEMATIC_EXTRACT_TRACE", str(trace))
    started = client.post(
        f"/api/projects/{project['id']}/jobs",
        json={"type": "replaystudio_extract", "payload": {"replay_id": replay["id"]}},
    )
    failed = wait_job(client, started.json()["id"], timeout=8)
    assert failed["status"] == "failed", failed
    assert [item["step_name"] for item in failed["checkpoints"]] == ["resolve_copy"]
    assert not trace.exists()
    fail.unlink()
    client.post(f"/api/jobs/{failed['id']}/resume")
    finished = wait_job(client, failed["id"], timeout=8)
    assert finished["status"] == "succeeded", finished
    assert trace.read_text(encoding="utf-8").count("\n") == 1


def test_timeline_blocks_a_player_with_no_position_and_warns_on_partial(client, tmp_path, fake_extractor):
    project, replay, _source, _before = _import(client, tmp_path)
    started = client.post(
        f"/api/projects/{project['id']}/jobs",
        json={"type": "replaystudio_extract", "payload": {"replay_id": replay["id"]}},
    )
    assert wait_job(client, started.json()["id"], timeout=8)["status"] == "succeeded"
    document = client.get(f"/api/projects/{project['id']}/timeline").json()
    assert document["notReplayModFormat"] is True
    assert "ReplayMod" in document["note"]
    assert document["format"] == "ai-cinematic-director.directing"
    assert len(document["sections"]) == 1
    whole = document["sections"][0]
    assert whole["label"] == "전체"
    assert whole["lead"]["name"] == "sune5"
    assert whole["lead"]["entityId"] == 157
    assert whole["leadCoverage"] == "partial"
    assert whole["leadWarning"]
    assert whole["startMs"] == 0
    assert whole["endMs"] == 9809
    choices = {item["uuid"]: item for item in whole["playerChoices"]}
    assert choices[RECORDER]["selectable"] is True
    assert choices[OTHER]["selectable"] is False

    blocked = client.post(
        f"/api/projects/{project['id']}/timeline/sections",
        json={
            "replay_id": replay["id"],
            "start_ms": 2000,
            "end_ms": 3000,
            "label": "빈 구간",
            "lead_player_uuid": OTHER,
        },
    )
    assert blocked.status_code == 400
    assert blocked.json()["code"] == "no_position"

    covered = client.post(
        f"/api/projects/{project['id']}/timeline/sections",
        json={
            "replay_id": replay["id"],
            "start_ms": 500,
            "end_ms": 1500,
            "label": "걸음",
            "lead_player_uuid": RECORDER,
        },
    )
    assert covered.status_code == 201, covered.text
    section = next(item for item in covered.json()["sections"] if item["label"] == "걸음")
    assert section["leadCoverage"] == "full"
    assert section["leadWarning"] is None

    renamed = client.patch(f"/api/timeline/sections/{section['id']}", json={"label": "가까운 길"})
    assert renamed.status_code == 200
    assert any(item["label"] == "가까운 길" for item in renamed.json()["sections"])

    split = client.post(f"/api/timeline/sections/{whole['id']}/split", json={})
    assert split.status_code == 200
    assert len(split.json()["sections"]) == 3
