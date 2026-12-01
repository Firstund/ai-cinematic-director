"""Java discovery and the Temurin download that Cloudflare was rejecting."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from cinematic_director.errors import UserFacingError
from cinematic_director.java_runtime import (
    TEMURIN_WINDOWS_X64_JDK_PAGE,
    USER_AGENT,
    _failure_message,
    _installed_javas,
    download_urls,
    open_download,
    resolve_java,
)


def _script(path: Path, major: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\necho 'openjdk version \"{major}.0.1\"' >&2\n", encoding="utf-8")
    path.chmod(0o755)


def test_program_files_layout_is_found_without_downloading(tmp_path, monkeypatch):
    java = tmp_path / "Eclipse Adoptium" / "jdk-17.0.13+11" / "bin" / "java"
    _script(java, 17)
    monkeypatch.setattr("cinematic_director.java_runtime._java_name", lambda: "java")
    monkeypatch.setattr("cinematic_director.java_runtime._install_roots", lambda: [tmp_path])
    monkeypatch.delenv("JAVA_HOME", raising=False)
    monkeypatch.delenv("CINEMATIC_JAVA", raising=False)
    monkeypatch.setattr("cinematic_director.java_runtime.shutil.which", lambda _name: None)

    def fail_download(_dest):
        raise AssertionError("an installed Java 17 must skip the download")

    monkeypatch.setattr("cinematic_director.java_runtime._download_temurin", fail_download)
    assert resolve_java(tmp_path / "repo") == str(java)


def test_java_home_and_path_are_used_before_a_download(tmp_path, monkeypatch):
    home = tmp_path / "jdk-17"
    java = home / "bin" / "java"
    _script(java, 17)
    monkeypatch.setenv("JAVA_HOME", f'"{home}"')
    monkeypatch.delenv("CINEMATIC_JAVA", raising=False)
    monkeypatch.setattr("cinematic_director.java_runtime.shutil.which", lambda _name: None)
    monkeypatch.setattr("cinematic_director.java_runtime._install_roots", lambda: [])
    monkeypatch.setattr(
        "cinematic_director.java_runtime._download_temurin",
        lambda _dest: (_ for _ in ()).throw(AssertionError("JAVA_HOME should win")),
    )
    assert resolve_java(tmp_path / "repo") == str(java)


def test_java_11_does_not_count_as_installed(tmp_path, monkeypatch):
    old = tmp_path / "Eclipse Adoptium" / "jdk-11" / "bin" / "java"
    _script(old, 11)
    monkeypatch.setattr("cinematic_director.java_runtime._java_name", lambda: "java")
    monkeypatch.setattr("cinematic_director.java_runtime._install_roots", lambda: [tmp_path])
    monkeypatch.delenv("JAVA_HOME", raising=False)
    monkeypatch.delenv("CINEMATIC_JAVA", raising=False)
    monkeypatch.setattr("cinematic_director.java_runtime.shutil.which", lambda _name: None)
    seen: list[Path] = []

    def fake_download(dest: Path) -> Path:
        seen.append(dest)
        good = dest / "extracted" / "bin" / "java"
        _script(good, 17)
        return good

    monkeypatch.setattr("cinematic_director.java_runtime._download_temurin", fake_download)
    chosen = resolve_java(tmp_path / "repo")
    assert seen
    assert chosen != str(old)
    assert chosen.endswith("/bin/java")


def test_windows_vendor_directory_lists_java_exe(tmp_path, monkeypatch):
    exe = tmp_path / "Eclipse Adoptium" / "jdk-17.0.21.1+2" / "bin" / "java.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    monkeypatch.setattr("cinematic_director.java_runtime._java_name", lambda: "java.exe")
    found = _installed_javas([tmp_path])
    assert found == [exe]


def test_download_sends_user_agent_and_uses_the_github_asset_after_403(tmp_path, monkeypatch):
    monkeypatch.setattr("cinematic_director.java_runtime._platform", lambda: ("windows", "x64"))
    monkeypatch.setattr("cinematic_director.java_runtime._install_roots", lambda: [])
    monkeypatch.delenv("JAVA_HOME", raising=False)
    monkeypatch.delenv("CINEMATIC_JAVA", raising=False)
    monkeypatch.setattr("cinematic_director.java_runtime.shutil.which", lambda _name: None)
    seen: list[tuple[str, str]] = []
    payload = _zip_with_java()

    def fake_urlopen(request, timeout=120):
        del timeout
        header = request.get_header("User-agent") or request.get_header("User-Agent") or ""
        seen.append((request.full_url, header))
        if "api.adoptium.net" in request.full_url:
            raise HTTPError(request.full_url, 403, "Forbidden", hdrs=None, fp=None)
        return io.BytesIO(payload)

    monkeypatch.setattr("cinematic_director.java_runtime.urlopen", fake_urlopen)
    monkeypatch.setattr("cinematic_director.java_runtime._java_name", lambda: "java")
    chosen = resolve_java(tmp_path / "repo")
    assert len(seen) == 2
    assert "api.adoptium.net" in seen[0][0]
    assert "github.com/adoptium/temurin17-binaries/releases/download/" in seen[1][0]
    for _url, agent in seen:
        assert agent == USER_AGENT
        assert "Python-urllib" not in agent
    assert Path(chosen).is_file()
    assert _major_of(chosen) == 17


def test_both_download_urls_fail_with_the_windows_jdk_link(tmp_path, monkeypatch):
    monkeypatch.setattr("cinematic_director.java_runtime._platform", lambda: ("windows", "x64"))
    monkeypatch.setattr("cinematic_director.java_runtime._install_roots", lambda: [])
    monkeypatch.delenv("JAVA_HOME", raising=False)
    monkeypatch.delenv("CINEMATIC_JAVA", raising=False)
    monkeypatch.setattr("cinematic_director.java_runtime.shutil.which", lambda _name: None)

    def fake_urlopen(request, timeout=120):
        del timeout
        raise HTTPError(request.full_url, 403, "Forbidden", hdrs=None, fp=None)

    monkeypatch.setattr("cinematic_director.java_runtime.urlopen", fake_urlopen)
    with pytest.raises(UserFacingError) as caught:
        resolve_java(tmp_path / "repo")
    message = caught.value.message
    assert "HTTP Error 403: Forbidden" in message
    assert TEMURIN_WINDOWS_X64_JDK_PAGE in message
    assert "start.bat" in message
    assert "Temurin 17 Windows x64 JDK" in message


def test_download_urls_are_the_api_then_the_pinned_release():
    urls = download_urls("windows", "x64")
    assert urls[0] == (
        "https://api.adoptium.net/v3/binary/latest/17/ga/windows/x64/jdk/hotspot/normal/eclipse?project=jdk"
    )
    assert urls[1].startswith("https://github.com/adoptium/temurin17-binaries/releases/download/")
    assert urls[1].endswith("OpenJDK17U-jdk_x64_windows_hotspot_17.0.21.1_2.zip")


def test_failure_message_names_the_windows_installer():
    text = _failure_message("HTTP Error 403: Forbidden")
    assert TEMURIN_WINDOWS_X64_JDK_PAGE in text
    assert "start.bat" in text


def test_real_windows_jdk_url_returns_a_zip():
    """The request that failed on the user's PC. Reads only the zip magic."""
    for url in download_urls("windows", "x64"):
        try:
            with open_download(url, timeout=60) as response:
                status = getattr(response, "status", 200)
                magic = response.read(4)
        except URLError as exc:
            pytest.skip(f"network unavailable: {exc}")
        assert status == 200, url
        assert magic == b"PK\x03\x04", url


def _zip_with_java() -> bytes:
    script = "#!/bin/sh\necho 'openjdk version \"17.0.21\"' >&2\n".encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo("jdk-17/bin/java")
        info.external_attr = 0o755 << 16
        archive.writestr(info, script)
    return buffer.getvalue()


def _major_of(path: str) -> int:
    from cinematic_director.java_runtime import _major

    return _major(Path(path))
