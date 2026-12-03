import json

from cinematic_director.api.app import _seed_settings
from cinematic_director.config import Settings
from cinematic_director.db import Database


def test_old_default_model_id_is_replaced_on_startup(tmp_path):
    db = Database(tmp_path / "app.sqlite")
    db.setting_set("lm_studio_model", "qwen/qwen3-vl")
    settings = Settings(
        data_dir=tmp_path,
        host="127.0.0.1",
        port=8765,
        frontend_dist=tmp_path / "frontend",
        lm_studio_base_url="http://127.0.0.1:9/v1",
        lm_studio_api_key="",
        open_browser=False,
    )
    _seed_settings(db, settings)
    assert db.setting_get("lm_studio_model") == "qwen/qwen3-vl-8b"
    db.setting_set("lm_studio_model", "custom/other-model")
    _seed_settings(db, settings)
    assert db.setting_get("lm_studio_model") == "custom/other-model"


def test_health_and_capabilities(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["phase"] == 3
    body = client.get("/api/capabilities").json()
    types = {item["type"]: item["available"] for item in body["jobs"]}
    assert types["demo"] is True
    assert types["replay_import"] is True
    assert types["replaystudio_extract"] is True
    assert types["video_import"] is True
    assert types["ffmpeg_extract_frames"] is True
    assert types["analysis_replay"] is True
    assert types["qwen_analyze_frames"] is True


def test_create_list_rename_project(client):
    created = client.post("/api/projects", json={"name": "  생존 촬영  "})
    assert created.status_code == 201
    project = created.json()
    assert project["name"] == "생존 촬영"
    listed = client.get("/api/projects").json()
    assert listed[0]["id"] == project["id"]
    renamed = client.patch(f"/api/projects/{project['id']}", json={"name": "다른 이름"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "다른 이름"
    missing = client.get("/api/projects/does-not-exist")
    assert missing.status_code == 404


def test_empty_name_is_rejected(client):
    response = client.post("/api/projects", json={"name": "   "})
    assert response.status_code == 400
    assert "이름" in response.json()["detail"]


def test_analyze_job_requires_a_replay(client):
    project = client.post("/api/projects", json={"name": "계획"}).json()
    response = client.post(
        f"/api/projects/{project['id']}/jobs",
        json={"type": "qwen_analyze_frames", "payload": {}},
    )
    assert response.status_code == 400
    assert "replay_id" in response.json()["detail"]
    assert client.get(f"/api/projects/{project['id']}/jobs").json() == []


def test_frontend_missing_page(client):
    response = client.get("/")
    assert response.status_code == 503
    assert "start.bat" in response.text


def test_openapi_is_available(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json()["info"]["title"]


def test_settings_do_not_echo_the_api_key(client):
    saved = client.put(
        "/api/settings",
        json={"lm_studio_base_url": "http://127.0.0.1:9", "lm_studio_api_key": "secret-token"},
    )
    assert saved.status_code == 200
    blob = json.dumps(saved.json(), ensure_ascii=False)
    assert "secret-token" not in blob
    assert saved.json()["lm_studio_base_url"] == "http://127.0.0.1:9/v1"
    assert saved.json()["api_key_mode"] == "custom"
    again = client.get("/api/settings")
    assert "secret-token" not in again.text
    cleared = client.put(
        "/api/settings",
        json={"lm_studio_base_url": "http://localhost:1234/v1", "lm_studio_api_key": ""},
    )
    assert cleared.json()["api_key_mode"] == "default_placeholder"


def test_filesystem_list_shows_directories_and_mcpr_only(client, tmp_path):
    folder = tmp_path / "clips"
    folder.mkdir()
    (folder / "notes.txt").write_text("hidden", encoding="utf-8")
    (folder / ".secret").mkdir()
    (folder / "take.mcpr").write_bytes(b"pk")
    nested = folder / "more"
    nested.mkdir()
    response = client.get("/api/fs/list", params={"path": str(folder)})
    assert response.status_code == 200
    body = response.json()
    kinds = {(item["name"], item["kind"]) for item in body["entries"]}
    assert ("more", "dir") in kinds
    assert ("take.mcpr", "mcpr") in kinds
    names = {item["name"] for item in body["entries"]}
    assert "notes.txt" not in names
    assert ".secret" not in names
    assert "hidden" not in response.text
