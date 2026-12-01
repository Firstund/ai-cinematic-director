from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from cinematic_director.api.app import create_app
from cinematic_director.config import Settings


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        host="127.0.0.1",
        port=8765,
        frontend_dist=tmp_path / "frontend-dist",
        lm_studio_base_url="http://127.0.0.1:9/v1",
        lm_studio_api_key="",
        open_browser=False,
    )


@pytest.fixture
def app(settings):
    return create_app(settings)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


def wait_job(client: TestClient, job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200, response.text
        last = response.json()
        if last["status"] in {"succeeded", "failed", "cancelled", "interrupted"}:
            return last
        time.sleep(0.02)
    raise AssertionError(f"job did not finish: {last}")
