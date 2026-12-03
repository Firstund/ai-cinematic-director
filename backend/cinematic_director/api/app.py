"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from cinematic_director import __version__
from cinematic_director.api.routes import register_routes
from cinematic_director.config import (
    DEFAULT_LM_BASE_URL,
    DEFAULT_LM_MODEL,
    PREVIOUS_DEFAULT_LM_MODEL,
    Settings,
    load_settings,
)
from cinematic_director.db import Database
from cinematic_director.errors import UserFacingError
from cinematic_director.jobs.runner import EventHub, JobRunner
from cinematic_director.lmstudio import normalize_base_url

logger = logging.getLogger(__name__)

MISSING_FRONTEND = """<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<title>AI 시네마틱 디렉터</title>
<body style="font-family: sans-serif; max-width: 40rem; margin: 3rem auto; line-height: 1.5">
<h1>화면 파일이 아직 없습니다</h1>
<p>start.bat 으로 실행하면 화면을 만든 뒤 이 주소로 엽니다.</p>
<p>이미 서버만 켠 경우라면, frontend 폴더에서 <code>npm install</code> 과 <code>npm run build</code> 를 실행하세요.</p>
</body>
</html>
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.data_dir / "app.sqlite")
    _seed_settings(db, cfg)
    hub = EventHub()
    runner = JobRunner(db, hub)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        runner.recover_on_startup()
        if cfg.open_browser:
            _open_browser_later(cfg)
        yield
        runner.shutdown()

    app = FastAPI(
        title="AI Minecraft Cinematic Director",
        version=__version__,
        description="Phase 3 local API. The original .mcpr is never modified.",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = db
    app.state.hub = hub
    app.state.runner = runner
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_routes(app)
    _register_errors(app)
    _register_frontend(app, cfg)
    return app


def _seed_settings(db: Database, cfg: Settings) -> None:
    if db.setting_get("lm_studio_base_url") is None:
        try:
            url = normalize_base_url(cfg.lm_studio_base_url)
        except UserFacingError:
            url = DEFAULT_LM_BASE_URL
        db.setting_set("lm_studio_base_url", url)
    if db.setting_get("lm_studio_api_key") is None:
        db.setting_set("lm_studio_api_key", cfg.lm_studio_api_key or "")
    stored_model = db.setting_get("lm_studio_model")
    if stored_model is None or stored_model.strip() in {"", PREVIOUS_DEFAULT_LM_MODEL}:
        db.setting_set("lm_studio_model", DEFAULT_LM_MODEL)
    for key, value in (
        ("segment_event_weight", "1"),
        ("segment_visual_weight", "1"),
        ("segment_min_ms", "3000"),
        ("segment_tolerance_ms", "2000"),
        ("segment_use_ai", "1"),
    ):
        if db.setting_get(key) is None:
            db.setting_set(key, value)


def _open_browser_later(cfg: Settings) -> None:
    import threading
    import webbrowser

    host = "127.0.0.1" if cfg.host == "localhost" else cfg.host
    url = f"http://{host}:{cfg.port}"

    def _open() -> None:
        webbrowser.open(url)

    threading.Timer(0.5, _open).start()


def _register_errors(app: FastAPI) -> None:
    @app.exception_handler(UserFacingError)
    async def on_user(request: Request, exc: UserFacingError):
        del request
        return JSONResponse(
            {"detail": exc.message, "code": exc.code},
            status_code=exc.status_code,
        )

    @app.exception_handler(RequestValidationError)
    async def on_validation(request: Request, exc: RequestValidationError):
        del request
        return JSONResponse(
            {"detail": "입력값을 확인해 주세요.", "code": "validation_error"},
            status_code=422,
        )

    @app.exception_handler(StarletteHTTPException)
    async def on_http(request: Request, exc: StarletteHTTPException):
        if isinstance(exc.detail, str):
            return JSONResponse({"detail": exc.detail, "code": "http_error"}, status_code=exc.status_code)
        return await http_exception_handler(request, exc)

    @app.exception_handler(Exception)
    async def on_unexpected(request: Request, exc: Exception):
        logger.exception("request failed: %s", request.url.path)
        return JSONResponse(
            {"detail": "예기치 않은 오류가 났습니다. 검은 창의 마지막 줄을 남겨 두세요.", "code": "internal"},
            status_code=500,
        )


def _register_frontend(app: FastAPI, cfg: Settings) -> None:
    @app.get("/", include_in_schema=False)
    @app.get("/{full_path:path}", include_in_schema=False)
    def frontend(full_path: str = ""):
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse({"detail": "없는 주소입니다.", "code": "not_found"}, status_code=404)
        dist = cfg.frontend_dist
        if not (dist / "index.html").is_file():
            return HTMLResponse(MISSING_FRONTEND, status_code=503)
        if full_path:
            candidate = (dist / full_path).resolve()
            try:
                candidate.relative_to(dist.resolve())
            except ValueError:
                candidate = dist / "index.html"
            if candidate.is_file():
                return FileResponse(candidate)
        return FileResponse(dist / "index.html")
