import hashlib
import io
import os
from pathlib import Path

from tests.conftest import wait_job
from tests.replay_factory import SAMPLE_METADATA, write_mcpr


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_import_copies_metadata_and_leaves_the_original_untouched(client, tmp_path, monkeypatch):
    source = write_mcpr(tmp_path / "world" / "clip.mcpr")
    before = source.read_bytes()
    digest = _sha(source)
    os.chmod(source, 0o444)
    real_open = io.open

    def guarded(file, mode="r", *args, **kwargs):
        if isinstance(file, (str, Path)) and Path(file).resolve() == source.resolve():
            if any(flag in mode for flag in ("w", "a", "x", "+")):
                raise AssertionError(f"original opened with mode {mode}")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(io, "open", guarded)
    try:
        project = client.post("/api/projects", json={"name": "원본 보호"}).json()
        quoted = f'"{source}"'
        started = client.post(
            f"/api/projects/{project['id']}/replays",
            json={"source_path": quoted},
        )
        assert started.status_code == 202, started.text
        job = wait_job(client, started.json()["id"])
        assert job["status"] == "succeeded", job
        replays = client.get(f"/api/projects/{project['id']}/replays").json()
        assert len(replays) == 1
        replay = replays[0]
        assert replay["sha256"] == digest
        assert replay["original_path"] == str(source.resolve())
        assert replay["entered_path"] == str(source)
        assert replay["zip_valid"] is True
        assert replay["metadata_present"] is True
        assert replay["summary"]["mcversion"] == SAMPLE_METADATA["mcversion"]
        assert replay["summary"]["duration"] == 9809
        assert replay["metadata"]["mcversion"] == "1.21.1"
        copy = Path(replay["copy_path"])
        assert copy.is_file()
        assert copy.resolve() != source.resolve()
        assert copy.read_bytes() == before
        assert source.read_bytes() == before
        assert _sha(source) == digest
    finally:
        os.chmod(source, 0o644)


def test_missing_metadata_is_recorded_without_inventing_fields(client, tmp_path):
    source = write_mcpr(tmp_path / "empty-meta.mcpr", include_metadata=False)
    project = client.post("/api/projects", json={"name": "메타 없음"}).json()
    started = client.post(
        f"/api/projects/{project['id']}/replays",
        json={"source_path": str(source)},
    )
    job = wait_job(client, started.json()["id"])
    assert job["status"] == "succeeded", job
    replay = client.get(f"/api/projects/{project['id']}/replays").json()[0]
    assert replay["metadata_present"] is False
    assert replay["summary"] == {}
    assert replay["metadata"] is None


def test_invalid_json_metadata_fails_and_keeps_the_copy(client, tmp_path):
    source = write_mcpr(tmp_path / "broken.mcpr", raw_metadata=b"{")
    before = source.read_bytes()
    project = client.post("/api/projects", json={"name": "깨진 메타"}).json()
    started = client.post(
        f"/api/projects/{project['id']}/replays",
        json={"source_path": str(source)},
    )
    job = wait_job(client, started.json()["id"])
    assert job["status"] == "failed"
    assert "JSON" in job["error"]
    assert source.read_bytes() == before
    replay = client.get(f"/api/projects/{project['id']}/replays").json()[0]
    assert replay["metadata_error"]
    assert Path(replay["copy_path"]).is_file()


def test_non_zip_is_rejected(client, tmp_path):
    source = tmp_path / "nope.mcpr"
    source.write_bytes(b"this is not a zip")
    before = source.read_bytes()
    project = client.post("/api/projects", json={"name": "가짜"}).json()
    started = client.post(
        f"/api/projects/{project['id']}/replays",
        json={"source_path": str(source)},
    )
    job = wait_job(client, started.json()["id"])
    assert job["status"] == "failed"
    assert "ZIP" in job["error"]
    assert source.read_bytes() == before
    replay = client.get(f"/api/projects/{project['id']}/replays").json()[0]
    assert replay["zip_valid"] is False


def test_delete_project_removes_the_copy_only(client, tmp_path):
    source = write_mcpr(tmp_path / "keep.mcpr")
    project = client.post("/api/projects", json={"name": "삭제"}).json()
    started = client.post(
        f"/api/projects/{project['id']}/replays",
        json={"source_path": str(source)},
    )
    job = wait_job(client, started.json()["id"])
    assert job["status"] == "succeeded"
    copy = Path(client.get(f"/api/projects/{project['id']}/replays").json()[0]["copy_path"])
    assert copy.is_file()
    deleted = client.delete(f"/api/projects/{project['id']}")
    assert deleted.status_code == 200
    assert source.is_file()
    assert not copy.exists()
    assert client.get(f"/api/projects/{project['id']}").status_code == 404


def test_unknown_metadata_key_is_preserved(client, tmp_path):
    payload = {"mcversion": "1.21.1", "futureField": 3}
    source = write_mcpr(tmp_path / "extra.mcpr", metadata=payload)
    project = client.post("/api/projects", json={"name": "추가 키"}).json()
    started = client.post(
        f"/api/projects/{project['id']}/replays",
        json={"source_path": str(source)},
    )
    job = wait_job(client, started.json()["id"])
    assert job["status"] == "succeeded", job
    replay = client.get(f"/api/projects/{project['id']}/replays").json()[0]
    assert replay["metadata"]["futureField"] == 3
    assert replay["uninterpreted_keys"] == ["futureField"]
    assert "futureField" not in replay["summary"]
