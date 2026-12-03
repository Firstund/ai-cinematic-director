import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cinematic_director.lm_client import LmClient
from cinematic_director.segment_fuse import (
    _apply_one_judgement,
    _drop_rejected,
    event_candidates,
    fuse_candidates,
    judge_boundary,
)
from cinematic_director.visual_bounds import histogram_distance, score_frames, visual_candidates
from tests.conftest import wait_job
from tests.replay_factory import write_mcpr

FAKE = Path(__file__).resolve().parent / "fake_extract.py"
EDGE = 16 * 16 * 3


def _solid(red: int, green: int, blue: int) -> bytes:
    pixel = bytes((red, green, blue))
    return pixel * (16 * 16)


def test_histogram_distance_is_zero_for_the_same_color_and_high_for_opposites():
    red = _solid(220, 20, 20)
    assert histogram_distance(red, red) == 0
    assert histogram_distance(red, _solid(20, 20, 220)) > 0.5


def test_visual_jump_becomes_a_candidate():
    samples = [
        {"replay_ms": 0, "diff": 0.0, "brightness_delta": 0.0},
        {"replay_ms": 4000, "diff": 0.6, "brightness_delta": 0.01},
    ]
    found = visual_candidates(samples)
    assert found[0]["source"] == "visual"
    assert found[0]["t_ms"] == 4000
    assert "색" in found[0]["reason"]


def test_nearby_event_and_visual_cuts_merge_and_keep_a_death():
    rules = [
        {"start_ms": 0, "end_ms": 10000, "kind": "explore"},
        {"start_ms": 10000, "end_ms": 20000, "kind": "combat"},
    ]
    events = event_candidates(rules, [5000])
    visuals = [{"t_ms": 10800, "score": 0.7, "source": "visual", "kind": None, "hard": False, "reason": "화면 색이 갑자기 바뀌었습니다."}]
    segments, ambiguous = fuse_candidates(
        20000,
        events,
        visuals,
        rules,
        event_weight=1,
        visual_weight=1,
        tolerance_ms=2000,
        min_ms=3000,
        max_ms=90000,
    )
    starts = [item["start_ms"] for item in segments]
    assert 0 in starts
    assert any(abs(item - 5000) <= 1 for item in starts)
    assert any(9000 <= item <= 12000 for item in starts)
    assert segments[-1]["end_ms"] == 20000
    death = next(item for item in events if item["hard"])
    judgement_target = {**death, "rejected": False}
    _apply_one_judgement(judgement_target, {"is_boundary": False, "reason": "아니오", "label": "explore"})
    assert judgement_target.get("rejected") is not True


def test_failed_model_answer_keeps_the_fused_cut():
    boundary = {"t_ms": 4000, "score": 0.5, "sources": ["visual"], "hard": False, "reason": "화면", "rejected": False}
    _apply_one_judgement(boundary, None)
    assert boundary["rejected"] is False
    assert boundary["fallback"]
    segments = [{"start_ms": 0, "end_ms": 4000, "hard_start": False, "hard_end": False}, {"start_ms": 4000, "end_ms": 8000, "hard_start": False, "hard_end": False}]
    boundary["rejected"] = True
    _drop_rejected(segments, [boundary])
    assert len(segments) == 1
    assert segments[0]["end_ms"] == 8000


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/v1/models":
            body = {"data": [{"id": "qwen/qwen3-vl-8b"}]}
        elif self.path == "/api/v1/models":
            body = {
                "models": [
                    {
                        "key": "qwen/qwen3-vl-8b",
                        "type": "llm",
                        "capabilities": {"vision": True},
                        "loaded_instances": [{"config": {"context_length": 8192}}],
                    }
                ]
            }
        else:
            self.send_error(404)
            return
        self._send(200, body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.posts.append(raw)  # type: ignore[attr-defined]
        name = ((raw.get("response_format") or {}).get("json_schema") or {}).get("name")
        if self.server.bad and name == "boundary_judgement":  # type: ignore[attr-defined]
            content = "{"
        elif name == "event_judgement":
            content = json.dumps(
                {"keep": True, "t_ms": 8000, "kind": "idle", "reason": "화면이 멈춰 있습니다.", "confidence": 0.61},
                ensure_ascii=False,
            )
        else:
            content = json.dumps({"is_boundary": True, "reason": "색이 바뀝니다.", "label": "explore"}, ensure_ascii=False)
        self._send(200, {"choices": [{"message": {"content": content}}]})

    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        return


def _server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.posts = []  # type: ignore[attr-defined]
    server.bad = False  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _project(client, tmp_path, monkeypatch):
    monkeypatch.setenv("CINEMATIC_EXTRACT_COMMAND", str(FAKE))
    source = write_mcpr(tmp_path / "clip.mcpr")
    before = source.read_bytes()
    project = client.post("/api/projects", json={"name": "융합"}).json()
    job = wait_job(client, client.post(f"/api/projects/{project['id']}/replays", json={"source_path": str(source)}).json()["id"])
    assert job["status"] == "succeeded"
    replay = client.get(f"/api/projects/{project['id']}/replays").json()[0]
    extracted = wait_job(
        client,
        client.post(
            f"/api/projects/{project['id']}/jobs",
            json={"type": "replaystudio_extract", "payload": {"replay_id": replay["id"]}},
        ).json()["id"],
        timeout=8,
    )
    assert extracted["status"] == "succeeded"
    return project, replay, source, before


def test_job_without_frames_says_it_used_events_only_and_keeps_locks(client, tmp_path, monkeypatch):
    project, replay, source, before = _project(client, tmp_path, monkeypatch)
    added = client.post(
        f"/api/projects/{project['id']}/timeline/sections",
        json={"replay_id": replay["id"], "start_ms": 0, "end_ms": 2000, "label": "내 구간"},
    )
    locked = next(item for item in added.json()["sections"] if item["label"] == "내 구간")
    client.put(
        "/api/settings",
        json={"lm_studio_base_url": "http://127.0.0.1:9/v1", "segment_use_ai": False},
    )
    started = client.post(
        f"/api/projects/{project['id']}/timeline/segment-job",
        json={"replay_id": replay["id"]},
    ).json()
    finished = wait_job(client, started["id"], timeout=8)
    assert finished["status"] == "succeeded", finished
    assert "게임 기록만" in finished["result"]["notice"]
    timeline = client.get(f"/api/projects/{project['id']}/timeline", params={"replay_id": replay["id"]}).json()
    kept = next(item for item in timeline["sections"] if item["id"] == locked["id"])
    assert kept["locked"] is True and kept["endMs"] == 2000
    assert any("게임 기록만" in (item.get("fusionNotice") or "") for item in timeline["sections"])
    assert source.read_bytes() == before


def test_bad_boundary_json_falls_back_and_still_finishes(client, tmp_path, monkeypatch):
    server = _server()
    server.bad = True
    try:
        project, replay, source, before = _project(client, tmp_path, monkeypatch)
        port = server.server_address[1]
        client.put(
            "/api/settings",
            json={
                "lm_studio_base_url": f"http://127.0.0.1:{port}/v1",
                "lm_studio_model": "qwen/qwen3-vl-8b",
                "segment_use_ai": True,
            },
        )
        started = client.post(
            f"/api/projects/{project['id']}/timeline/segment-job",
            json={"replay_id": replay["id"]},
        ).json()
        finished = wait_job(client, started["id"], timeout=8)
        assert finished["status"] == "succeeded", finished
        assert source.read_bytes() == before
    finally:
        server.shutdown()


def _jpeg(path: Path, color: str) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=64x36",
            "-frames:v",
            "1",
            str(path),
        ],
        check=True,
    )


def test_score_frames_reads_synthetic_jpegs(tmp_path):
    red = tmp_path / "red.jpg"
    blue = tmp_path / "blue.jpg"
    _jpeg(red, "red")
    _jpeg(blue, "blue")
    scored = score_frames(
        [
            {"path": str(red), "replayTimeMs": 0},
            {"path": str(blue), "replayTimeMs": 4000},
        ],
        "ffmpeg",
    )
    assert scored is not None
    assert len(scored) == 2
    assert scored[1]["diff"] > 0.5


def test_judge_retries_a_broken_answer_then_keeps_the_cut(tmp_path):
    server = _server()
    server.bad = True
    frame = tmp_path / "still.jpg"
    frame.write_bytes(
        bytes.fromhex(
            "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f0000010501010101010100000000000000000102030405060708090a0bffda00080001000100003f00fbffd9"
        )
    )
    port = server.server_address[1]
    client = LmClient(f"http://127.0.0.1:{port}/v1", "", "qwen/qwen3-vl-8b", timeout_s=5, transport_retries=0)
    boundary = {"t_ms": 4000, "reason": "화면 색이 갑자기 바뀌었습니다."}
    try:
        result = judge_boundary(
            client,
            boundary,
            [{"path": str(frame), "file": frame.name, "replayTimeMs": 3000}],
            "피격, 사망, 블록 변경 없음",
            9809,
        )
    finally:
        server.shutdown()
    assert result is None
    assert len(server.posts) == 2
    assert boundary["fallback"]
    sent = json.dumps(server.posts)
    assert "boundary_judgement" in sent
    assert "image_url" in sent
    assert ".mp4" not in sent


def _attach_frames(client, project, replay_id, folder: Path, moments: list[int]) -> None:
    manifest = {
        "format": "ai-cinematic-director.frames",
        "frames": [
            {"index": index, "file": f"f_{index:06d}.jpg", "videoTimeMs": moment, "replayTimeMs": moment}
            for index, moment in enumerate(moments)
        ],
    }
    manifest_path = folder / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    db = client.app.state.db
    db.video_upsert(
        {
            "id": "video-fuse",
            "project_id": project["id"],
            "replay_id": replay_id,
            "job_id": None,
            "original_path": str(folder / "source.mp4"),
            "entered_path": str(folder / "source.mp4"),
            "original_filename": "analysis.mp4",
            "copy_path": str(folder / "source.mp4"),
            "sha256": "abc",
            "size_bytes": 10,
            "probe": {"durationMs": 9809, "fps": 1, "width": 64, "height": 36},
        }
    )
    db.mapping_upsert("video-fuse", project["id"], {"offsetMs": 0, "speed": 1, "method": "default", "replayId": replay_id})
    db.frame_set_insert("frames-fuse", project["id"], "video-fuse", None, str(manifest_path))


def test_job_asks_the_mock_about_an_ambiguous_visual_cut(client, tmp_path, monkeypatch):
    server = _server()
    try:
        project, replay, source, before = _project(client, tmp_path, monkeypatch)
        folder = Path(project["workspace_dir"]) / "videos" / "video-fuse" / "frames"
        folder.mkdir(parents=True)
        _jpeg(folder / "f_000000.jpg", "gray")
        _jpeg(folder / "f_000001.jpg", "gray")
        _attach_frames(client, project, replay["id"], folder, [0, 8000])
        port = server.server_address[1]
        client.put(
            "/api/settings",
            json={
                "lm_studio_base_url": f"http://127.0.0.1:{port}/v1",
                "lm_studio_model": "qwen/qwen3-vl-8b",
                "segment_use_ai": True,
                "segment_min_ms": 1000,
            },
        )
        started = client.post(
            f"/api/projects/{project['id']}/timeline/segment-job",
            json={"replay_id": replay["id"]},
        ).json()
        finished = wait_job(client, started["id"], timeout=20)
        assert finished["status"] == "succeeded", finished
        sent = json.dumps(server.posts)
        assert "event_judgement" in sent
        timeline = client.get(f"/api/projects/{project['id']}/timeline", params={"replay_id": replay["id"]}).json()
        assert any(section["source"] == "fused" for section in timeline["sections"])
        refined = client.get(f"/api/projects/{project['id']}/events/refinement", params={"replay_id": replay["id"]}).json()
        assert refined["active"] is True
        assert any("ai" in (item.get("provenance") or []) for item in refined["events"])
        assert source.read_bytes() == before
    finally:
        server.shutdown()
