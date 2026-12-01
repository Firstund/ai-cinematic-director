import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cinematic_director.lmstudio import check_connection


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.seen_auth.append(self.headers.get("Authorization"))  # type: ignore[attr-defined]
        spec = self.server.routes.get(self.path)  # type: ignore[attr-defined]
        if spec is None:
            self.send_error(404)
            return
        status, body = spec
        data = json.dumps(body).encode()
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
    server.seen_auth = []  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _vision_model(**overrides):
    model = {
        "type": "llm",
        "key": "qwen/qwen3-vl",
        "display_name": "Qwen3 VL",
        "format": "gguf",
        "quantization": {"name": "Q4_K_M", "bits_per_weight": 4},
        "max_context_length": 262144,
        "loaded_instances": [
            {"id": "qwen/qwen3-vl", "config": {"context_length": 8192}}
        ],
        "capabilities": {"vision": True},
        "extra_undocumented": "ignore-me",
    }
    model.update(overrides)
    return model


def test_loaded_vision_model_reports_context_length():
    server = _server()
    try:
        server.routes["/v1/models"] = (200, {"data": [{"id": "qwen/qwen3-vl", "owned_by": "unused"}]})
        server.routes["/api/v1/models"] = (200, {"models": [_vision_model()]})
        port = server.server_address[1]
        report = check_connection(f"http://127.0.0.1:{port}/v1", "", timeout=3)
    finally:
        server.shutdown()
    assert report["reachable"] is True
    assert report["auth_ok"] is True
    assert report["openai_models"]["ids"] == ["qwen/qwen3-vl"]
    assert report["vision_model_loaded"] is True
    assert report["selected_vision_model"] == "qwen/qwen3-vl"
    assert report["loaded_context_length"] == 8192
    assert report["context_length_exposed"] is True
    model = report["native_models"]["models"][0]
    assert model["quantization_name"] == "Q4_K_M"
    assert model["format"] == "gguf"
    assert "extra_undocumented" not in model
    assert "owned_by" not in report["openai_models"]
    assert server.seen_auth[0] == "Bearer lm-studio"


def test_context_length_is_omitted_when_the_field_is_absent():
    server = _server()
    try:
        model = _vision_model(
            loaded_instances=[{"id": "qwen/qwen3-vl", "config": {"flash_attention": True}}]
        )
        server.routes["/v1/models"] = (200, {"data": [{"id": "qwen/qwen3-vl"}]})
        server.routes["/api/v1/models"] = (200, {"models": [model]})
        port = server.server_address[1]
        report = check_connection(f"http://127.0.0.1:{port}/v1", None, timeout=3)
    finally:
        server.shutdown()
    assert report["vision_model_loaded"] is True
    assert report["context_length_exposed"] is False
    assert report["loaded_context_length"] is None
    assert any("context_length" in note for note in report["notes"])


def test_unloaded_vision_model_is_not_reported_as_loaded():
    server = _server()
    try:
        model = _vision_model(loaded_instances=[])
        server.routes["/v1/models"] = (200, {"data": [{"id": "qwen/qwen3-vl"}]})
        server.routes["/api/v1/models"] = (200, {"models": [model]})
        port = server.server_address[1]
        report = check_connection(f"http://127.0.0.1:{port}/v1", "", timeout=3)
    finally:
        server.shutdown()
    assert report["vision_model_loaded"] is False
    assert report["selected_vision_model"] is None
    assert report["loaded_context_length"] is None


def test_unreachable_server():
    report = check_connection("http://127.0.0.1:9/v1", "", timeout=1)
    assert report["reachable"] is False
    assert report["vision_model_loaded"] is None
    assert report["loaded_context_length"] is None


def test_auth_failure_is_reachable_but_not_ok():
    server = _server()
    try:
        server.routes["/v1/models"] = (401, {"error": "bad token"})
        server.routes["/api/v1/models"] = (401, {"error": "bad token"})
        port = server.server_address[1]
        report = check_connection(f"http://127.0.0.1:{port}/v1", "real-token", timeout=3)
    finally:
        server.shutdown()
    assert report["reachable"] is True
    assert report["auth_ok"] is False
    assert report["vision_model_loaded"] is None
    assert server.seen_auth[0] == "Bearer real-token"
    assert "real-token" not in json.dumps(report)


def test_status_route_uses_the_saved_key(client):
    server = _server()
    try:
        server.routes["/v1/models"] = (200, {"data": [{"id": "qwen/qwen3-vl"}]})
        server.routes["/api/v1/models"] = (200, {"models": [_vision_model()]})
        port = server.server_address[1]
        saved = client.put(
            "/api/settings",
            json={
                "lm_studio_base_url": f"http://127.0.0.1:{port}/v1",
                "lm_studio_api_key": "route-token",
            },
        )
        assert saved.status_code == 200
        response = client.get("/api/lmstudio/status")
        assert response.status_code == 200
        body = response.json()
    finally:
        server.shutdown()
    assert body["vision_model_loaded"] is True
    assert body["loaded_context_length"] == 8192
    assert "route-token" not in response.text
    assert "Bearer route-token" in server.seen_auth
