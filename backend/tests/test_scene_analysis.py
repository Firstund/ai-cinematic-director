import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tests.conftest import wait_job
from tests.replay_factory import write_mcpr

FIXTURES = Path(__file__).resolve().parent / "fixtures"
RECORDER = "68f1d16f-498b-493a-9611-fb4e04d223b2"
TINY_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f0000010501010101010100000000000000000102030405060708090a0bffda00080001000100003f00fbffd9"
)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        spec = self.server.routes.get(self.path)  # type: ignore[attr-defined]
        if spec is None:
            self.send_error(404)
            return
        status, body = spec
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        body = json.loads(raw.decode("utf-8"))
        self.server.posts.append(body)  # type: ignore[attr-defined]
        name = ((body.get("response_format") or {}).get("json_schema") or {}).get("name")
        if self.server.fail_analysis and name == "scene_analysis":  # type: ignore[attr-defined]
            content = "{"
        elif name == "chunk_observation":
            content = (FIXTURES / "lm_recorded_observation.json").read_text(encoding="utf-8")
        else:
            content = (FIXTURES / "lm_recorded_analysis.json").read_text(encoding="utf-8")
            if self.server.split:  # type: ignore[attr-defined]
                parsed = json.loads(content)
                parsed["boundary_suggestion"] = {"action": "split", "at_ms": 4000, "reason": "여기서 움직임이 잦아듭니다."}
                content = json.dumps(parsed)
        payload = {"choices": [{"message": {"content": content}}]}
        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        return


def _server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.routes = {  # type: ignore[attr-defined]
        "/v1/models": (200, {"data": [{"id": "qwen/qwen3-vl"}]}),
        "/api/v1/models": (
            200,
            {
                "models": [
                    {
                        "key": "qwen/qwen3-vl",
                        "capabilities": {"vision": True},
                        "loaded_instances": [{"config": {"context_length": 8192}}],
                    }
                ]
            },
        ),
    }
    server.posts = []  # type: ignore[attr-defined]
    server.fail_analysis = False  # type: ignore[attr-defined]
    server.split = False  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _prepare(client, tmp_path, monkeypatch):
    monkeypatch.setenv("CINEMATIC_EXTRACT_COMMAND", str(Path(__file__).resolve().parent / "fake_extract.py"))
    project = client.post("/api/projects", json={"name": "분석"}).json()
    source = write_mcpr(tmp_path / "take.mcpr")
    before = source.read_bytes()
    job = client.post(f"/api/projects/{project['id']}/replays", json={"source_path": str(source)}).json()
    assert wait_job(client, job["id"])["status"] == "succeeded"
    replay_id = client.get(f"/api/projects/{project['id']}/replays").json()[0]["id"]
    extract = client.post(
        f"/api/projects/{project['id']}/jobs",
        json={"type": "replaystudio_extract", "payload": {"replay_id": replay_id}},
    ).json()
    assert wait_job(client, extract["id"])["status"] == "succeeded"
    workspace = Path(project["workspace_dir"])
    video_id = "video123"
    frames = workspace / "videos" / video_id / "frames"
    frames.mkdir(parents=True)
    (frames / "f_000000.jpg").write_bytes(TINY_JPEG)
    manifest = {
        "format": "ai-cinematic-director.frames",
        "frames": [{"index": 0, "file": "f_000000.jpg", "videoTimeMs": 4000, "replayTimeMs": 4000}],
        "chunking": {"framesPerChunk": 8},
    }
    manifest_path = frames / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    db = client.app.state.db  # type: ignore[attr-defined]
    db.video_upsert(
        {
            "id": video_id,
            "project_id": project["id"],
            "replay_id": replay_id,
            "job_id": None,
            "original_path": str(tmp_path / "analysis.mp4"),
            "entered_path": str(tmp_path / "analysis.mp4"),
            "original_filename": "analysis.mp4",
            "copy_path": str(workspace / "videos" / video_id / "source.mp4"),
            "sha256": "abc",
            "size_bytes": 10,
            "probe": {"durationMs": 9809, "fps": 12, "width": 320, "height": 180},
        }
    )
    db.mapping_upsert(video_id, project["id"], {"offsetMs": 0, "speed": 1, "method": "default", "replayId": replay_id})
    db.frame_set_insert("frames1", project["id"], video_id, None, str(manifest_path))
    return project, replay_id, source, before


def test_mock_analysis_caches_and_does_not_send_mp4(client, tmp_path, monkeypatch):
    server = _server()
    try:
        project, replay_id, source, before = _prepare(client, tmp_path, monkeypatch)
        port = server.server_address[1]
        saved = client.put(
            "/api/settings",
            json={"lm_studio_base_url": f"http://127.0.0.1:{port}/v1", "lm_studio_model": "qwen/qwen3-vl"},
        )
        assert saved.status_code == 200
        started = client.post(f"/api/projects/{project['id']}/analyze", json={"replay_id": replay_id}).json()
        job = wait_job(client, started["id"], timeout=8)
        assert job["status"] == "succeeded", job
        assert job["result"]["sections"][0]["status"] == "ok"
        assert job["result"]["sections"][0]["cached"] is False
        body = json.dumps(server.posts)
        assert "image_url" in body
        assert "video_url" not in body
        assert ".mp4" not in body
        calls = len(server.posts)
        again = client.post(f"/api/projects/{project['id']}/analyze", json={"replay_id": replay_id}).json()
        second = wait_job(client, again["id"], timeout=8)
        assert second["result"]["sections"][0]["cached"] is True
        assert len(server.posts) == calls
        listed = client.get(f"/api/projects/{project['id']}/analyses", params={"replay_id": replay_id}).json()
        analysis = listed["analyses"][0]
        assert analysis["document"]["summary_ko"]
        assert analysis["model"] == "qwen/qwen3-vl"
        assert analysis["promptVersion"] == "phase3-v1"
        assert source.read_bytes() == before
    finally:
        server.shutdown()


def _explore_proposal(client, tmp_path, monkeypatch, server):
    project, replay_id, source, before = _prepare(client, tmp_path, monkeypatch)
    segmented = client.post(f"/api/projects/{project['id']}/timeline/segment", json={"replay_id": replay_id}).json()
    explore = next(item for item in segmented["sections"] if item["kind"] == "explore")
    port = server.server_address[1]
    client.put(
        "/api/settings",
        json={"lm_studio_base_url": f"http://127.0.0.1:{port}/v1", "lm_studio_model": "qwen/qwen3-vl"},
    )
    started = client.post(
        f"/api/projects/{project['id']}/analyze",
        json={"replay_id": replay_id, "section_ids": [explore["id"]]},
    ).json()
    job = wait_job(client, started["id"], timeout=8)
    assert job["status"] == "succeeded", job
    listed = client.get(f"/api/projects/{project['id']}/analyses", params={"replay_id": replay_id}).json()
    proposal = next(item for item in listed["proposals"] if item["sectionId"] == explore["id"] and item["status"] == "pending")
    return project, replay_id, source, before, explore, proposal


def test_reject_leaves_the_section_unchanged(client, tmp_path, monkeypatch):
    server = _server()
    server.split = True
    try:
        project, replay_id, source, before, explore, proposal = _explore_proposal(client, tmp_path, monkeypatch, server)
        rejected = client.post(f"/api/boundary-proposals/{proposal['id']}/reject")
        assert rejected.status_code == 200
        assert rejected.json()["status"] == "rejected"
        same = client.get(f"/api/projects/{project['id']}/timeline", params={"replay_id": replay_id}).json()
        assert any(item["id"] == explore["id"] and item["endMs"] == explore["endMs"] for item in same["sections"])
        assert source.read_bytes() == before
    finally:
        server.shutdown()


def test_accept_split_locks_the_new_bounds(client, tmp_path, monkeypatch):
    server = _server()
    server.split = True
    try:
        project, replay_id, source, before, explore, proposal = _explore_proposal(client, tmp_path, monkeypatch, server)
        assert proposal["validation"]["acceptable"] is True
        accepted = client.post(f"/api/boundary-proposals/{proposal['id']}/accept")
        assert accepted.status_code == 200, accepted.text
        pieces = [item for item in accepted.json()["sections"] if item["startMs"] < explore["endMs"] and item["endMs"] > explore["startMs"]]
        assert any(item["endMs"] == 4000 and item["locked"] for item in pieces)
        assert any(item["startMs"] == 4000 and item["locked"] for item in pieces)
        assert source.read_bytes() == before
    finally:
        server.shutdown()


def test_invalid_model_json_is_retried_then_failed(client, tmp_path, monkeypatch):
    server = _server()
    server.fail_analysis = True
    try:
        project, replay_id, _source, _before = _prepare(client, tmp_path, monkeypatch)
        port = server.server_address[1]
        client.put(
            "/api/settings",
            json={"lm_studio_base_url": f"http://127.0.0.1:{port}/v1", "lm_studio_model": "qwen/qwen3-vl"},
        )
        started = client.post(f"/api/projects/{project['id']}/analyze", json={"replay_id": replay_id}).json()
        job = wait_job(client, started["id"], timeout=8)
        assert job["status"] == "succeeded", job
        assert job["result"]["sections"][0]["status"] == "failed"
        analysis_posts = [item for item in server.posts if "scene_analysis" in json.dumps(item)]
        assert len(analysis_posts) == 2
    finally:
        server.shutdown()


def test_user_section_stays_locked_and_split_is_only_a_proposal(client, tmp_path, monkeypatch):
    server = _server()
    server.split = True
    try:
        project, replay_id, source, before = _prepare(client, tmp_path, monkeypatch)
        added = client.post(
            f"/api/projects/{project['id']}/timeline/sections",
            json={"replay_id": replay_id, "start_ms": 0, "end_ms": 3000, "label": "내 구간"},
        )
        assert added.status_code == 201
        mine = next(item for item in added.json()["sections"] if item["label"] == "내 구간")
        assert mine["locked"] is True
        segmented = client.post(
            f"/api/projects/{project['id']}/timeline/segment",
            json={"replay_id": replay_id},
        )
        assert segmented.status_code == 200
        kept = next(item for item in segmented.json()["sections"] if item["id"] == mine["id"])
        assert kept["startMs"] == 0 and kept["endMs"] == 3000 and kept["locked"] is True
        assert all(item["kind"] != "pickup" for item in segmented.json()["sections"])
        port = server.server_address[1]
        client.put(
            "/api/settings",
            json={"lm_studio_base_url": f"http://127.0.0.1:{port}/v1", "lm_studio_model": "qwen/qwen3-vl"},
        )
        started = client.post(
            f"/api/projects/{project['id']}/analyze",
            json={"replay_id": replay_id, "section_ids": [mine["id"]]},
        ).json()
        job = wait_job(client, started["id"], timeout=8)
        assert job["status"] == "succeeded", job
        listed = client.get(f"/api/projects/{project['id']}/analyses", params={"replay_id": replay_id}).json()
        proposal = next(item for item in listed["proposals"] if item["sectionId"] == mine["id"])
        assert proposal["status"] == "blocked"
        refused = client.post(f"/api/boundary-proposals/{proposal['id']}/accept")
        assert refused.status_code == 400
        still = client.get(f"/api/projects/{project['id']}/timeline", params={"replay_id": replay_id}).json()
        kept = next(item for item in still["sections"] if item["id"] == mine["id"])
        assert kept["endMs"] == 3000
        assert source.read_bytes() == before
    finally:
        server.shutdown()


def _list_8b(server) -> None:
    server.routes["/v1/models"] = (200, {"data": [{"id": "qwen/qwen3-vl-8b"}, {"id": "text-embedding-nomic"}]})
    server.routes["/api/v1/models"] = (
        200,
        {
            "models": [
                {
                    "key": "qwen/qwen3-vl-8b",
                    "type": "llm",
                    "capabilities": {"vision": True},
                    "loaded_instances": [{"config": {"context_length": 8192}}],
                },
                {
                    "key": "text-embedding-nomic",
                    "type": "embedding",
                    "capabilities": {"vision": False},
                    "loaded_instances": [{"config": {"context_length": 2048}}],
                },
            ]
        },
    )


def test_job_uses_the_loaded_8b_id_when_the_saved_id_is_the_old_short_name(client, tmp_path, monkeypatch):
    server = _server()
    _list_8b(server)
    try:
        project, replay_id, source, before = _prepare(client, tmp_path, monkeypatch)
        port = server.server_address[1]
        saved = client.put(
            "/api/settings",
            json={"lm_studio_base_url": f"http://127.0.0.1:{port}/v1", "lm_studio_model": "qwen/qwen3-vl"},
        )
        assert saved.json()["lm_studio_model"] == "qwen/qwen3-vl"
        started = client.post(
            f"/api/projects/{project['id']}/jobs",
            json={
                "type": "qwen_analyze_frames",
                "payload": {"replay_id": replay_id, "model": "stale-snapshot"},
            },
        ).json()
        job = wait_job(client, started["id"], timeout=8)
        assert job["status"] == "succeeded", job
        assert job["result"]["model"] == "qwen/qwen3-vl-8b"
        sent = {item.get("model") for item in server.posts}
        assert sent == {"qwen/qwen3-vl-8b"}
        assert source.read_bytes() == before
    finally:
        server.shutdown()


def test_resume_reads_the_model_saved_after_the_failure(client, tmp_path, monkeypatch):
    server = _server()
    server.routes["/api/v1/models"] = (
        200,
        {
            "models": [
                {
                    "key": "qwen/qwen3-vl",
                    "type": "llm",
                    "capabilities": {"vision": True},
                    "loaded_instances": [{"config": {"context_length": 8192}}],
                },
                {
                    "key": "other-vision",
                    "type": "llm",
                    "capabilities": {"vision": True},
                    "loaded_instances": [{"config": {"context_length": 8192}}],
                },
            ]
        },
    )
    try:
        project, replay_id, _source, _before = _prepare(client, tmp_path, monkeypatch)
        port = server.server_address[1]
        client.put(
            "/api/settings",
            json={"lm_studio_base_url": f"http://127.0.0.1:{port}/v1", "lm_studio_model": "missing-model"},
        )
        started = client.post(f"/api/projects/{project['id']}/analyze", json={"replay_id": replay_id}).json()
        failed = wait_job(client, started["id"], timeout=8)
        assert failed["status"] == "failed"
        assert "missing-model" in (failed["error"] or "")
        client.app.state.db.checkpoint_add(
            started["id"],
            0,
            "resolve",
            {"replay_id": replay_id, "model": "qwen/qwen3-vl", "section_ids": None},
        )
        client.put(
            "/api/settings",
            json={"lm_studio_base_url": f"http://127.0.0.1:{port}/v1", "lm_studio_model": "qwen/qwen3-vl"},
        )
        server.posts.clear()
        resumed = client.post(f"/api/jobs/{started['id']}/resume")
        assert resumed.status_code == 200
        job = wait_job(client, started["id"], timeout=8)
        assert job["status"] == "succeeded", job
        assert job["result"]["model"] == "qwen/qwen3-vl"
        assert {item.get("model") for item in server.posts} == {"qwen/qwen3-vl"}
    finally:
        server.shutdown()
