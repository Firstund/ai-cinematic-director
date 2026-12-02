"""FFmpeg discovery and the download that falls back to a pinned LGPL build."""

from __future__ import annotations

import io
import shutil
import zipfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest

from cinematic_director.errors import UserFacingError
from cinematic_director.ffmpeg_runtime import (
    MANUAL_INSTALL_PAGE,
    USER_AGENT,
    _failure_message,
    download_urls,
    resolve_ffmpeg,
)


def _script(path: Path, kind: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\necho '{kind} version 8.1'\n", encoding="utf-8")
    path.chmod(0o755)


def test_system_ffmpeg_is_used_without_downloading(tmp_path, monkeypatch):
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg is not installed")
    monkeypatch.delenv("CINEMATIC_FFMPEG", raising=False)
    monkeypatch.delenv("CINEMATIC_FFPROBE", raising=False)

    def fail_download(_dest):
        raise AssertionError("an installed ffmpeg must skip the download")

    monkeypatch.setattr("cinematic_director.ffmpeg_runtime._download_ffmpeg", fail_download)
    tools = resolve_ffmpeg(tmp_path / "repo")
    assert tools.source == "path"
    assert Path(tools.ffmpeg).is_file()
    assert Path(tools.ffprobe).is_file()


def test_env_path_wins_over_a_download(tmp_path, monkeypatch):
    ffmpeg = tmp_path / "bin" / "ffmpeg"
    ffprobe = tmp_path / "bin" / "ffprobe"
    _script(ffmpeg, "ffmpeg")
    _script(ffprobe, "ffprobe")
    monkeypatch.setenv("CINEMATIC_FFMPEG", str(ffmpeg))
    monkeypatch.delenv("CINEMATIC_FFPROBE", raising=False)
    monkeypatch.setattr(
        "cinematic_director.ffmpeg_runtime._download_ffmpeg",
        lambda _dest: (_ for _ in ()).throw(AssertionError("CINEMATIC_FFMPEG should win")),
    )
    tools = resolve_ffmpeg(tmp_path / "repo")
    assert tools.source == "env"
    assert tools.ffmpeg == str(ffmpeg)
    assert tools.ffprobe == str(ffprobe)


def test_download_sends_a_browser_user_agent_and_uses_the_pinned_zip_after_403(tmp_path, monkeypatch):
    monkeypatch.setattr("cinematic_director.ffmpeg_runtime._platform", lambda: ("windows", "x64"))
    monkeypatch.setattr("cinematic_director.ffmpeg_runtime._ffmpeg_name", lambda: "ffmpeg")
    monkeypatch.setattr("cinematic_director.ffmpeg_runtime._probe_name", lambda: "ffprobe")
    monkeypatch.delenv("CINEMATIC_FFMPEG", raising=False)
    monkeypatch.delenv("CINEMATIC_FFPROBE", raising=False)
    monkeypatch.setattr("cinematic_director.ffmpeg_runtime.shutil.which", lambda _name: None)
    seen: list[tuple[str, str]] = []
    payload = _zip_with_tools()

    def fake_urlopen(request, timeout=180):
        del timeout
        header = request.get_header("User-agent") or request.get_header("User-Agent") or ""
        seen.append((request.full_url, header))
        if "/latest/" in request.full_url:
            raise HTTPError(request.full_url, 403, "Forbidden", hdrs=None, fp=None)
        return io.BytesIO(payload)

    monkeypatch.setattr("cinematic_director.ffmpeg_runtime.urlopen", fake_urlopen)
    tools = resolve_ffmpeg(tmp_path / "repo")
    assert len(seen) == 2
    assert "/latest/" in seen[0][0]
    assert "win64-lgpl" in seen[0][0]
    assert "autobuild-2026-07-31-14-10" in seen[1][0]
    assert seen[1][0].endswith("ffmpeg-n7.1.5-12-g1fdbca85aa-win64-lgpl-7.1.zip")
    for _url, agent in seen:
        assert agent == USER_AGENT
        assert "Mozilla" in agent
        assert "Python-urllib" not in agent
    assert Path(tools.ffmpeg).is_file()
    assert Path(tools.ffprobe).is_file()
    assert tools.source == "downloaded"


def test_both_download_urls_fail_with_the_manual_link(tmp_path, monkeypatch):
    monkeypatch.setattr("cinematic_director.ffmpeg_runtime._platform", lambda: ("windows", "x64"))
    monkeypatch.delenv("CINEMATIC_FFMPEG", raising=False)
    monkeypatch.delenv("CINEMATIC_FFPROBE", raising=False)
    monkeypatch.setattr("cinematic_director.ffmpeg_runtime.shutil.which", lambda _name: None)
    monkeypatch.setattr("cinematic_director.ffmpeg_runtime._installed_windows", lambda: [])

    def fake_urlopen(request, timeout=180):
        del timeout
        raise HTTPError(request.full_url, 403, "Forbidden", hdrs=None, fp=None)

    monkeypatch.setattr("cinematic_director.ffmpeg_runtime.urlopen", fake_urlopen)
    with pytest.raises(UserFacingError) as caught:
        resolve_ffmpeg(tmp_path / "repo")
    message = caught.value.message
    assert "HTTP Error 403: Forbidden" in message
    assert MANUAL_INSTALL_PAGE in message
    assert "win64-lgpl" in message
    assert "start.bat" in message


def test_download_urls_are_latest_then_the_pinned_release():
    urls = download_urls("windows", "x64")
    assert urls[0].endswith("/latest/ffmpeg-n8.1-latest-win64-lgpl-8.1.zip")
    assert "autobuild-2026-07-31-14-10" in urls[1]
    assert urls[1].endswith("ffmpeg-n7.1.5-12-g1fdbca85aa-win64-lgpl-7.1.zip")
    linux = download_urls("linux", "x64")
    assert linux[0].endswith("ffmpeg-n8.1-latest-linux64-lgpl-8.1.tar.xz")
    assert linux[1].endswith("ffmpeg-n7.1.5-12-g1fdbca85aa-linux64-lgpl-7.1.tar.xz")


def test_failure_message_names_the_windows_zip():
    text = _failure_message("HTTP Error 403: Forbidden")
    assert MANUAL_INSTALL_PAGE in text
    assert "start.bat" in text
    assert "shared" in text


def test_real_windows_ffmpeg_urls_return_a_zip():
    """The files a Windows PC downloads. Reads only the zip magic."""
    from urllib.request import urlopen

    for url in download_urls("windows", "x64"):
        request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*", "Range": "bytes=0-3"})
        try:
            with urlopen(request, timeout=60) as response:
                status = getattr(response, "status", 200)
                magic = response.read(4)
        except URLError as exc:
            pytest.skip(f"network unavailable: {exc}")
        assert status in {200, 206}, url
        assert magic == b"PK\x03\x04", url


def _zip_with_tools() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, kind in (("ffmpeg-n7.1/bin/ffmpeg", "ffmpeg"), ("ffmpeg-n7.1/bin/ffprobe", "ffprobe")):
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o755 << 16
            archive.writestr(info, f"#!/bin/sh\necho '{kind} version 7.1'\n".encode())
    return buffer.getvalue()
