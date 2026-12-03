import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cinematic_director.event_refine import (
    build_refinement,
    extra_candidates,
    judge_event,
    overlay_world,
    revert_refinement,
    save_refinement,
)
from cinematic_director.lm_client import LmClient
from cinematic_director.segment_events import GameEvent, World
from cinematic_director.visual_bounds import WIDE_BYTES, motion_magnitude, score_detail
from tests.conftest import wait_job
from tests.replay_factory import write_mcpr

FAKE = Path(__file__).resolve().parent / "fake_extract.py"


def test_motion_is_zero_for_the_same_frame_and_high_when_pixels_flip():
    pixel = bytes((10, 20, 30))
    same = pixel * 8
    assert motion_magnitude(same, same) == 0
    flipped = bytes((0, 0, 0)) * 8
    assert motion_magnitude(bytes((255, 255, 255)) * 8, flipped) > 0.9


def test_detail_score_on_synthetic_frames_sees_color_and_motion(tmp_path: Path):
    red = tmp_path / "red.jpg"
    blue = tmp_path / "blue.jpg"
    for path, color in ((red, "red"), (blue, "blue")):
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={color}:s=80x48", "-frames:v", "1", str(path)],
            check=True,
        )
    scored = score_detail(
        [{"path": str(red), "replayTimeMs": 0}, {"path": str(blue), "replayTimeMs": 2000}],
        "ffmpeg",
    )
    assert scored is not None
    assert len(scored[1]) and scored[1]["diff"] > 0.5
    assert scored[1]["motion"] > 0.3
    assert WIDE_BYTES == 64 * 36 * 3


def test_record_event_snaps_to_the_visual_peak_and_noise_is_dropped():
    raw = [
        {"t": 1000, "kind": "damage_event", "line": 3, "entityId": 7},
        {"t": 5000, "kind": "health", "line": 9, "entityId": None},
    ]
    samples = [
        {"replay_ms": 0, "diff": 0.0, "motion": 0.0, "brightness_delta": 0.0},
        {"replay_ms": 1800, "diff": 0.55, "motion": 0.05, "brightness_delta": 0.02},
        {"replay_ms": 5000, "diff": 0.01, "motion": 0.0, "brightness_delta": 0.0},
        {"replay_ms": 9000, "diff": 0.05, "motion": 0.02, "brightness_delta": 0.4},
    ]
    built = build_refinement(raw, samples, duration_ms=10000, tolerance_ms=2000)
    assert built["droppedNoise"] == 1
    damage = next(item for item in built["events"] if item["recordKind"] == "damage_event")
    assert damage["t"] == 1800
    assert damage["provenance"] == ["record", "visual"]
    assert damage["visuallyConfirmed"] is True
    flash = next(item for item in built["events"] if item["kind"] == "flash")
    assert flash["provenance"] == ["visual"]
    assert flash["recordRef"] is None
    world = World(duration_ms=10000, players=[], events=[GameEvent(t=1000, kind="damage_event", line=3)], entities={}, tracks={})
    overlaid = overlay_world(world, {"events": built["events"]})
    assert overlaid.events[0].t == 1800
    assert overlaid.events[0].kind == "damage_event"
    assert any(item["t_ms"] == 9000 for item in extra_candidates({"events": built["events"]}))


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/v1/models":
            body = {"data": [{"id": "qwen/qwen3-vl-8b"}]}
        elif self.path == "/api/v1/models":
            body = {"models": [{"key": "qwen/qwen3-vl-8b", "type": "llm", "capabilities": {"vision": True}, "loaded_instances": [{"config": {"context_length": 8192}}]}]}
        else:
            self.send_error(404)
            return
        self._send(200, body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.posts.append(raw)  # type: ignore[attr-defined]
        name = ((raw.get("response_format") or {}).get("json_schema") or {}).get("name")
        if self.server.bad:  # type: ignore[attr-defined]
            content = "{"
        elif name == "event_judgement":
            content = json.dumps({"keep": True, "t_ms": 1800, "kind": "damage", "reason": "화면이 흔들립니다.", "confidence": 0.66}, ensure_ascii=False)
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
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_bad_event_json_is_retried_once(tmp_path: Path):
    server = _server()
    server.bad = True
    frame = tmp_path / "a.jpg"
    frame.write_bytes(
        bytes.fromhex(
            "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f0000010501010101010100000000000000000102030405060708090a0bffda00080001000100003f00fbffd9"
        )
    )
    client = LmClient(f"http://127.0.0.1:{server.server_address[1]}/v1", "", "qwen/qwen3-vl-8b", timeout_s=5, transport_retries=0)
    event = {"t": 1800, "tRecord": 1000, "kind": "damage", "reason": "기록", "confidence": 0.36, "provenance": ["record"], "recordKind": "damage_event"}
    try:
        result = judge_event(client, event, [{"path": str(frame), "file": "a.jpg", "replayTimeMs": 1800}], "기록 없음", 10000)
    finally:
        server.shutdown()
    assert result is None
    assert len(server.posts) == 2
    assert event["fallback"]
    assert "event_judgement" in json.dumps(server.posts)


def test_refine_job_versions_events_and_revert_keeps_the_raw_file(client, tmp_path, monkeypatch):
    monkeypatch.setenv("CINEMATIC_EXTRACT_COMMAND", str(FAKE))
    source = write_mcpr(tmp_path / "clip.mcpr")
    before = source.read_bytes()
    project = client.post("/api/projects", json={"name": "사건"}).json()
    imported = wait_job(client, client.post(f"/api/projects/{project['id']}/replays", json={"source_path": str(source)}).json()["id"])
    assert imported["status"] == "succeeded"
    replay = client.get(f"/api/projects/{project['id']}/replays").json()[0]
    extracted = wait_job(
        client,
        client.post(f"/api/projects/{project['id']}/jobs", json={"type": "replaystudio_extract", "payload": {"replay_id": replay["id"]}}).json()["id"],
        timeout=8,
    )
    assert extracted["status"] == "succeeded"
    folder = Path(project["workspace_dir"]) / "videos" / "video-refine" / "frames"
    folder.mkdir(parents=True)
    for name, color in (("f_000000.jpg", "red"), ("f_000001.jpg", "blue")):
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={color}:s=80x48", "-frames:v", "1", str(folder / name)],
            check=True,
        )
    manifest = {
        "format": "ai-cinematic-director.frames",
        "frames": [
            {"index": 0, "file": "f_000000.jpg", "videoTimeMs": 0, "replayTimeMs": 0},
            {"index": 1, "file": "f_000001.jpg", "videoTimeMs": 4000, "replayTimeMs": 4000},
        ],
    }
    manifest_path = folder / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    db = client.app.state.db
    db.video_upsert(
        {
            "id": "video-refine",
            "project_id": project["id"],
            "replay_id": replay["id"],
            "job_id": None,
            "original_path": str(folder / "source.mp4"),
            "entered_path": str(folder / "source.mp4"),
            "original_filename": "analysis.mp4",
            "copy_path": str(folder / "source.mp4"),
            "sha256": "abc",
            "size_bytes": 10,
            "probe": {"durationMs": 9809, "fps": 1, "width": 80, "height": 48},
        }
    )
    db.mapping_upsert("video-refine", project["id"], {"offsetMs": 0, "speed": 1, "method": "default", "replayId": replay["id"]})
    db.frame_set_insert("frames-refine", project["id"], "video-refine", None, str(manifest_path))
    events_path = next(Path(project["workspace_dir"]).glob("extractions/*/events.jsonl"))
    raw_bytes = events_path.read_bytes()
    server = _server()
    try:
        client.put(
            "/api/settings",
            json={"lm_studio_base_url": f"http://127.0.0.1:{server.server_address[1]}/v1", "lm_studio_model": "qwen/qwen3-vl-8b", "segment_use_ai": True},
        )
        started = client.post(f"/api/projects/{project['id']}/events/refine-job", json={"replay_id": replay["id"]}).json()
        finished = wait_job(client, started["id"], timeout=20)
        assert finished["status"] == "succeeded", finished
        body = client.get(f"/api/projects/{project['id']}/events/refinement", params={"replay_id": replay["id"]}).json()
        assert body["active"] is True
        assert body["version"] == 1
        assert body["events"]
        assert any(item["provenanceLabel"] for item in body["events"])
        assert events_path.read_bytes() == raw_bytes
        assert source.read_bytes() == before
        reverted = client.post(f"/api/projects/{project['id']}/events/refinement/revert", json={"replay_id": replay["id"]})
        assert reverted.status_code == 200
        assert reverted.json()["active"] is False
        assert events_path.read_bytes() == raw_bytes
        saved = save_refinement(Path(project["workspace_dir"]), replay["id"], {"events": [], "extractionSha": "other"})
        assert saved["version"] == 2
        revert_refinement(Path(project["workspace_dir"]), replay["id"])
    finally:
        server.shutdown()
