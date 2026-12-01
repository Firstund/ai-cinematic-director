"""Uvicorn entry: `python -m cinematic_director.main`."""

from __future__ import annotations

import logging

from cinematic_director.api.app import create_app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = create_app()


def serve() -> None:
    import uvicorn

    cfg = app.state.settings
    host = "127.0.0.1" if cfg.host == "localhost" else cfg.host
    print("AI 시네마틱 디렉터를 시작합니다.")
    print(f"브라우저 주소: http://{host}:{cfg.port}")
    print("이 창을 닫으면 프로그램도 같이 끝납니다.")
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info")


if __name__ == "__main__":
    serve()
