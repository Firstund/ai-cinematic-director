#!/usr/bin/env python3
"""Install what the app needs, build the web UI, and start the local server.

The Windows launcher is start.bat. This file is what that launcher runs.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
VENV = ROOT / ".venv"
PYPROJECT = ROOT / "backend" / "pyproject.toml"


def main() -> int:
    parser = argparse.ArgumentParser(description="AI 시네마틱 디렉터를 실행합니다.")
    parser.add_argument("--no-browser", action="store_true", help="브라우저를 자동으로 열지 않습니다.")
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()

    if sys.version_info < (3, 10):
        print(f"Python 3.10 이상이 필요합니다. 지금 버전: {sys.version}")
        return 1

    os.chdir(ROOT)
    if Path(sys.prefix).resolve() != VENV.resolve():
        py = _venv_python()
        if not py.exists():
            print("Python 가상환경을 만듭니다. 처음 한 번만 조금 걸립니다.")
            subprocess.check_call([sys.executable, "-m", "venv", str(VENV)])
        os.execv(str(py), [str(py), str(Path(__file__).resolve()), *sys.argv[1:]])

    _require_node()
    _install_python()
    _install_frontend()
    host = "127.0.0.1"
    port = args.port or int(os.environ.get("CINEMATIC_PORT", "8765"))
    if not _port_free(host, port):
        print(f"{port}번 포트를 이미 쓰고 있습니다.")
        print("이전에 켠 검은 창이 있다면 그 창을 닫고 다시 실행하세요.")
        print(f"아니면 브라우저에서 http://127.0.0.1:{port} 를 열어 보세요.")
        return 1

    os.environ["CINEMATIC_HOST"] = host
    os.environ["CINEMATIC_PORT"] = str(port)
    os.environ["CINEMATIC_OPEN_BROWSER"] = "0" if args.no_browser else "1"
    print("화면을 준비했습니다. 서버를 켭니다.")
    from cinematic_director.main import serve

    serve()
    return 0


def _venv_python() -> Path:
    if os.name == "nt":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def _require_node() -> None:
    if shutil.which("node") and shutil.which("npm"):
        return
    print("Node.js 를 찾지 못했습니다.")
    print("https://nodejs.org/ 에서 LTS 버전을 설치한 뒤, 이 창을 닫고 start.bat 을 다시 실행하세요.")
    raise SystemExit(1)


def _install_python() -> None:
    digest = hashlib.sha256(PYPROJECT.read_bytes()).hexdigest()
    stamp = VENV / ".cinematic-stamp"
    if stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == digest:
        return
    print("파이썬 패키지를 설치합니다. 처음에는 인터넷이 필요하고 몇 분 걸릴 수 있습니다.")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-e", str(ROOT / "backend")])
    stamp.write_text(digest, encoding="utf-8")


def _frontend_fingerprint() -> str:
    chunks = [(FRONTEND / "package.json").read_bytes()]
    lock = FRONTEND / "package-lock.json"
    if lock.is_file():
        chunks.append(lock.read_bytes())
    return hashlib.sha256(b"\n".join(chunks)).hexdigest()


def _install_frontend() -> None:
    stamp = FRONTEND / "node_modules" / ".cinematic-stamp"
    if not stamp.is_file() or stamp.read_text(encoding="utf-8").strip() != _frontend_fingerprint():
        print("화면 구성 요소를 설치합니다. 처음에는 인터넷이 필요합니다.")
        _run(["npm", "install"], FRONTEND)
    print("화면을 만들고 있습니다.")
    _run(["npm", "run", "build"], FRONTEND)
    stamp.write_text(_frontend_fingerprint(), encoding="utf-8")


def _run(cmd: list[str], cwd: Path) -> None:
    print("+", " ".join(cmd))
    if os.name == "nt":
        subprocess.check_call(subprocess.list2cmdline(cmd), cwd=str(cwd), shell=True)
    else:
        subprocess.check_call(cmd, cwd=str(cwd))


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        print("설치 또는 빌드가 실패했습니다. 위의 빨간 글을 남겨 두세요.")
        raise SystemExit(exc.returncode) from exc
    except KeyboardInterrupt:
        print("\n종료합니다.")
        raise SystemExit(0) from None
