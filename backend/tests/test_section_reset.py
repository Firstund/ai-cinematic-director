import hashlib
import json
from pathlib import Path

from tests.conftest import wait_job
from tests.replay_factory import write_mcpr

FAKE = Path(__file__).resolve().parent / "fake_extract.py"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ready(client, tmp_path, monkeypatch):
    monkeypatch.setenv("CINEMATIC_EXTRACT_COMMAND", str(FAKE))
    source = write_mcpr(tmp_path / "clip.mcpr")
    before = source.read_bytes()
    project = client.post("/api/projects", json={"name": "초기화"}).json()
    imported = wait_job(
        client,
        client.post(f"/api/projects/{project['id']}/replays", json={"source_path": str(source)}).json()["id"],
    )
    assert imported["status"] == "succeeded"
    replay = client.get(f"/api/projects/{project['id']}/replays").json()[0]
    extracted = wait_job(
        client,
        client.post(
            f"/api/projects/{project['id']}/jobs",
            json={"type": "replaystudio_extract", "payload": {"replay_id": replay["id"]}},
        ).json()["id"],
        timeout=8,
    )
    assert extracted["status"] == "succeeded", extracted
    added = client.post(
        f"/api/projects/{project['id']}/timeline/sections",
        json={"replay_id": replay["id"], "start_ms": 0, "end_ms": 3000, "label": "잠긴 구간"},
    )
    assert added.status_code == 201
    locked = next(item for item in added.json()["sections"] if item["label"] == "잠긴 구간")
    assert locked["locked"] is True
    workspace = Path(project["workspace_dir"])
    copy_path = Path(replay["copy_path"])
    extraction = next((workspace / "extractions").glob("*/manifest.json"))
    frames = workspace / "videos" / "kept" / "frames"
    frames.mkdir(parents=True)
    frame = frames / "f_000000.jpg"
    frame.write_bytes(b"\xff\xd8\xff" + b"frame-bytes")
    cache = workspace / "analysis" / locked["id"]
    cache.mkdir(parents=True)
    (cache / "chunks-abc.json").write_text("{}", encoding="utf-8")
    (cache / "v001.json").write_text("{}", encoding="utf-8")
    segment_cache = workspace / "analysis" / "_segment_cache"
    segment_cache.mkdir(parents=True)
    (segment_cache / "last.json").write_text("{}", encoding="utf-8")
    db = client.app.state.db
    db.scene_analysis_insert(
        {
            "id": "analysis-1",
            "project_id": project["id"],
            "replay_id": replay["id"],
            "section_id": locked["id"],
            "version": 1,
            "status": "ok",
            "model": "qwen/qwen3-vl-8b",
            "prompt_version": "phase3-v1",
            "input_hash": "hash-1",
            "document": {"summary_ko": "테스트 분석", "status": "ok"},
            "error": None,
            "created_at": "2026-12-02T00:00:00Z",
        }
    )
    db.proposal_insert(
        {
            "id": "proposal-1",
            "project_id": project["id"],
            "replay_id": replay["id"],
            "section_id": locked["id"],
            "analysis_id": "analysis-1",
            "action": "split",
            "payload": {"action": "split", "at_ms": 1500, "reason": "테스트"},
            "validation": {"acceptable": False, "blocked": True, "reasons": ["잠김"], "gameSupported": False, "supportNote": ""},
            "status": "pending",
            "created_at": "2026-12-02T00:00:00Z",
        }
    )
    return project, replay, source, before, copy_path, extraction, frame, locked


def test_reset_clears_sections_and_caches_but_not_replay_files(client, tmp_path, monkeypatch):
    project, replay, source, before, copy_path, extraction, frame, locked = _ready(client, tmp_path, monkeypatch)
    copy_before = copy_path.read_bytes()
    manifest_before = extraction.read_bytes()
    frame_before = frame.read_bytes()
    reset = client.post(
        f"/api/projects/{project['id']}/timeline/reset",
        json={"replay_id": replay["id"]},
    )
    assert reset.status_code == 200, reset.text
    body = reset.json()
    assert body["deletedSections"] >= 2
    assert body["deletedLocked"] >= 1
    assert body["deletedAnalyses"] == 1
    assert body["deletedProposals"] == 1
    assert body["backupVersion"] == 1
    labels = [item["label"] for item in body["timeline"]["sections"]]
    assert labels == ["전체"]
    assert body["timeline"]["sections"][0]["locked"] is False
    assert body["timeline"]["sections"][0]["source"] == "default"
    listed = client.get(f"/api/projects/{project['id']}/analyses", params={"replay_id": replay["id"]}).json()
    assert listed["analyses"] == []
    assert listed["proposals"] == []
    workspace = Path(project["workspace_dir"])
    assert not (workspace / "analysis" / locked["id"]).exists()
    assert not (workspace / "analysis" / "_segment_cache").exists()
    snapshot = json.loads((workspace / "section-resets" / replay["id"] / "v001.json").read_text(encoding="utf-8"))
    assert any(item["label"] == "잠긴 구간" for item in snapshot["sections"])
    assert snapshot["analyses"][0]["document"]["summary_ko"] == "테스트 분석"
    assert source.read_bytes() == before
    assert copy_path.read_bytes() == copy_before
    assert extraction.read_bytes() == manifest_before
    assert frame.read_bytes() == frame_before

    again = client.post(
        f"/api/projects/{project['id']}/timeline/segment",
        json={"replay_id": replay["id"]},
    )
    assert again.status_code == 200
    assert all(item["label"] != "잠긴 구간" for item in again.json()["sections"])
    assert any(item["source"] == "rule" for item in again.json()["sections"])
    assert source.read_bytes() == before
    assert copy_path.read_bytes() == copy_before


def test_restore_brings_back_the_snapshot(client, tmp_path, monkeypatch):
    project, replay, source, before, copy_path, extraction, frame, locked = _ready(client, tmp_path, monkeypatch)
    copy_before = copy_path.read_bytes()
    manifest_before = extraction.read_bytes()
    frame_before = frame.read_bytes()
    client.post(f"/api/projects/{project['id']}/timeline/reset", json={"replay_id": replay["id"]})
    restored = client.post(
        f"/api/projects/{project['id']}/timeline/restore",
        json={"replay_id": replay["id"]},
    )
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["backupVersion"] == 1
    assert any(item["id"] == locked["id"] and item["label"] == "잠긴 구간" and item["locked"] for item in body["timeline"]["sections"])
    listed = client.get(f"/api/projects/{project['id']}/analyses", params={"replay_id": replay["id"]}).json()
    assert listed["analyses"][0]["document"]["summary_ko"] == "테스트 분석"
    assert listed["proposals"][0]["status"] == "pending"
    backups = client.get(
        f"/api/projects/{project['id']}/timeline/resets",
        params={"replay_id": replay["id"]},
    ).json()
    assert backups["backups"][0]["version"] == 1
    assert source.read_bytes() == before
    assert copy_path.read_bytes() == copy_before
    assert extraction.read_bytes() == manifest_before
    assert frame.read_bytes() == frame_before
