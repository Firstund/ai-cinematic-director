import socket
import threading

import httpx
import pytest
import uvicorn

from cinematic_director.api.app import create_app
from cinematic_director.cli import main
from cinematic_director.config import Settings
from tests.replay_factory import write_mcpr


class _Server(uvicorn.Server):
    def install_signal_handlers(self):
        return


@pytest.fixture
def api_url(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data",
        host="127.0.0.1",
        port=8765,
        frontend_dist=tmp_path / "dist",
        lm_studio_base_url="http://127.0.0.1:9/v1",
        lm_studio_api_key="",
        open_browser=False,
    )
    app = create_app(settings)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = _Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    deadline = threading.Event()

    def _ready() -> bool:
        try:
            httpx.get(url + "/api/health", timeout=0.3)
            return True
        except httpx.HTTPError:
            return False

    for _ in range(50):
        if _ready():
            break
        deadline.wait(0.05)
    else:
        server.should_exit = True
        raise RuntimeError("cli test server did not start")
    yield url
    server.should_exit = True
    thread.join(timeout=5)


def test_cli_creates_a_project_and_imports(api_url, tmp_path, capsys):
    code = main(["--api", api_url, "--json", "projects", "create", "--name", "CLI 프로젝트"])
    assert code == 0
    project = __import__("json").loads(capsys.readouterr().out)
    source = write_mcpr(tmp_path / "clip.mcpr")
    code = main(
        ["--api", api_url, "replays", "import", project["id"], "--file", str(source), "--wait", "--timeout", "10"]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "succeeded" in captured.out
    code = main(["--api", api_url, "--json", "replays", "list", project["id"]])
    assert code == 0
    replays = __import__("json").loads(capsys.readouterr().out)
    assert replays[0]["sha256"]
    assert replays[0]["summary"]["mcversion"] == "1.21.1"
