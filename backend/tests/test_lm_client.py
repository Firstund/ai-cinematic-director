import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from cinematic_director.errors import JobCancelled
from cinematic_director.lm_client import LmClient, LmRequestError, check_model, frames_for_budget


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        spec = self.server.routes.get(self.path)  # type: ignore[attr-defined]
        if spec is None:
            self.send_error(404)
            return
        status, body = spec
        self._send(status, body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        body = json.loads(raw.decode("utf-8"))
        self.server.posts.append(body)  # type: ignore[attr-defined]
        hold = self.server.hold_s  # type: ignore[attr-defined]
        if hold:
            entered = time.monotonic()
            self.server.spans.append([entered, None])  # type: ignore[attr-defined]
            time.sleep(hold)
            self.server.spans[-1][1] = time.monotonic()
        script = self.server.script  # type: ignore[attr-defined]
        if script:
            status, payload = script.pop(0)
            self._send(status, payload)
            return
        self._send(500, {"error": {"message": "no script"}})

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
    server.routes = {}  # type: ignore[attr-defined]
    server.posts = []  # type: ignore[attr-defined]
    server.script = []  # type: ignore[attr-defined]
    server.hold_s = 0  # type: ignore[attr-defined]
    server.spans = []  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _ok(text: str) -> tuple[int, dict]:
    return 200, {"choices": [{"message": {"content": text}}]}


def test_frames_budget_keeps_the_phase0_eight_frame_chunk():
    assert frames_for_budget(8192, 600) == 8
    assert frames_for_budget(2000, 400) < 8


def _native(key: str, *, model_type: str = "llm", vision: bool = True, loaded: bool = True) -> dict:
    return {
        "key": key,
        "type": model_type,
        "display_name": key,
        "capabilities": {"vision": vision},
        "loaded_instances": [{"config": {"context_length": 8192}}] if loaded else [],
    }


def _point(server, models: list[dict]) -> str:
    server.routes["/v1/models"] = (200, {"data": [{"id": item["key"]} for item in models]})
    server.routes["/api/v1/models"] = (200, {"models": models})
    return f"http://127.0.0.1:{server.server_address[1]}/v1"


def test_short_id_selects_the_one_model_that_starts_with_it():
    server = _server()
    try:
        url = _point(
            server,
            [
                _native("qwen/qwen3-vl-8b"),
                _native("text-embedding-nomic", model_type="embedding", vision=False),
            ],
        )
        report = check_model(url, "", "qwen/qwen3-vl", timeout=3)
    finally:
        server.shutdown()
    assert report["model_exact"] is False
    assert report["model_autoselected"] is True
    assert report["resolved_model"] == "qwen/qwen3-vl-8b"
    assert report["model_loaded"] is True
    assert [item["id"] for item in report["model_choices"]] == ["qwen/qwen3-vl-8b"]
    assert any("qwen/qwen3-vl-8b" in note for note in report["notes"])


def test_one_loaded_vision_model_is_used_when_the_id_does_not_match():
    server = _server()
    try:
        url = _point(
            server,
            [
                _native("qwen/qwen3-vl-8b"),
                _native("text-embedding-nomic", model_type="embedding", vision=False),
                _native("some-text-model", vision=False, loaded=False),
            ],
        )
        report = check_model(url, "", "missing-model", timeout=3)
    finally:
        server.shutdown()
    assert report["resolved_model"] == "qwen/qwen3-vl-8b"
    assert report["model_choice_reason"] == "only_loaded_vision"
    assert "text-embedding-nomic" not in {item["id"] for item in report["model_choices"]}


def test_two_loaded_vision_models_are_not_guessed():
    server = _server()
    try:
        url = _point(server, [_native("qwen/qwen3-vl-8b"), _native("other-vision")])
        report = check_model(url, "", "missing-model", timeout=3)
    finally:
        server.shutdown()
    assert report["resolved_model"] is None
    assert report["model_listed"] is False
    assert {item["id"] for item in report["model_choices"]} == {"qwen/qwen3-vl-8b", "other-vision"}
    joined = " ".join(report["notes"])
    assert "qwen/qwen3-vl-8b" in joined and "other-vision" in joined


def test_model_check_reads_the_configured_id():
    server = _server()
    try:
        server.routes["/v1/models"] = (200, {"data": [{"id": "qwen/qwen3-vl"}]})
        server.routes["/api/v1/models"] = (
            200,
            {
                "models": [
                    {
                        "key": "qwen/qwen3-vl",
                        "capabilities": {"vision": True},
                        "loaded_instances": [{"id": "qwen/qwen3-vl", "config": {"context_length": 8192}}],
                    }
                ]
            },
        )
        port = server.server_address[1]
        report = check_model(f"http://127.0.0.1:{port}/v1", "", "qwen/qwen3-vl", timeout=3)
    finally:
        server.shutdown()
    assert report["model_listed"] is True
    assert report["model_loaded"] is True
    assert report["model_context_length"] == 8192


def test_transport_error_is_retried_once_then_succeeds():
    server = _server()
    try:
        server.script = [(500, {"error": {"message": "busy"}}), _ok("확인")]
        port = server.server_address[1]
        client = LmClient(f"http://127.0.0.1:{port}/v1", "", "qwen/qwen3-vl", timeout_s=3, transport_retries=2, retry_pause_s=0)
        text = client.complete([{"role": "user", "content": "ping"}], max_tokens=8)
    finally:
        server.shutdown()
    assert text == "확인"
    assert len(server.posts) == 2


def test_timeout_is_reported_in_korean():
    server = _server()
    try:
        server.hold_s = 1.2
        server.script = [_ok("늦음")]
        port = server.server_address[1]
        client = LmClient(f"http://127.0.0.1:{port}/v1", "", "qwen/qwen3-vl", timeout_s=0.3, transport_retries=0)
        with pytest.raises(LmRequestError) as caught:
            client.complete([{"role": "user", "content": "ping"}])
    finally:
        server.shutdown()
    assert "초" in caught.value.message


def test_requests_do_not_overlap():
    server = _server()
    try:
        server.hold_s = 0.35
        server.script = [_ok("하나"), _ok("둘")]
        port = server.server_address[1]
        client = LmClient(f"http://127.0.0.1:{port}/v1", "", "qwen/qwen3-vl", timeout_s=5, transport_retries=0)
        results = []

        def run(word: str) -> None:
            results.append(client.complete([{"role": "user", "content": word}], max_tokens=8))

        first = threading.Thread(target=run, args=("a",))
        second = threading.Thread(target=run, args=("b",))
        first.start()
        time.sleep(0.05)
        second.start()
        first.join(5)
        second.join(5)
    finally:
        server.shutdown()
    assert sorted(results) == ["둘", "하나"]
    assert len(server.spans) == 2
    first_span, second_span = server.spans
    assert first_span[1] <= second_span[0] + 0.05


def test_cancel_while_waiting_does_not_send():
    server = _server()
    try:
        server.hold_s = 0.8
        server.script = [_ok("점유"), _ok("대기")]
        port = server.server_address[1]
        holder = LmClient(f"http://127.0.0.1:{port}/v1", "", "qwen/qwen3-vl", timeout_s=5, transport_retries=0)
        cancelled = {"value": False}
        waiter = LmClient(
            f"http://127.0.0.1:{port}/v1",
            "",
            "qwen/qwen3-vl",
            timeout_s=5,
            transport_retries=0,
            cancel=lambda: cancelled["value"],
        )
        box = {}

        def hold() -> None:
            box["held"] = holder.complete([{"role": "user", "content": "hold"}], max_tokens=8)

        def wait() -> None:
            try:
                waiter.complete([{"role": "user", "content": "wait"}], max_tokens=8)
                box["error"] = None
            except JobCancelled:
                box["error"] = "cancelled"

        first = threading.Thread(target=hold)
        second = threading.Thread(target=wait)
        first.start()
        time.sleep(0.1)
        second.start()
        time.sleep(0.1)
        cancelled["value"] = True
        second.join(3)
        first.join(3)
    finally:
        server.shutdown()
    assert box.get("error") == "cancelled"
    assert len(server.posts) == 1
