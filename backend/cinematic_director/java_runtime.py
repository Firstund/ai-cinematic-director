"""Find a Java 17+ runtime, or download a Temurin JDK into tools/jdk.

Adoptium's download site is behind Cloudflare. A request whose User-Agent is
Python's default ``Python-urllib`` is rejected with HTTP 403 and body
``error code: 1010`` before the redirect to GitHub. The download therefore
sends an explicit User-Agent and, if that API call still fails, uses a pinned
release file from adoptium/temurin17-binaries.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path
from urllib.request import Request, urlopen

from cinematic_director.errors import UserFacingError

_VERSION_RE = re.compile(r'version "(?:1\.)?(\d+)')

# Verified 2026-12-01: this value gets HTTP 200 from api.adoptium.net.
# ``Python-urllib/3.x`` is refused with 403.
USER_AGENT = "ai-cinematic-director/0.2 (Java runtime download; +https://github.com/Firstund/ai-cinematic-director)"

TEMURIN_WINDOWS_X64_JDK_PAGE = (
    "https://adoptium.net/temurin/releases/?version=17&os=windows&arch=x64&package=jdk"
)

# Pinned from the Adoptium 17 GA redirect on 2026-12-01 (jdk-17.0.21.1+2).
# Used only when the API URL fails. The same opener must send USER_AGENT.
_PINNED_ASSETS = {
    ("windows", "x64"): (
        "https://github.com/adoptium/temurin17-binaries/releases/download/"
        "jdk-17.0.21.1%2B2/OpenJDK17U-jdk_x64_windows_hotspot_17.0.21.1_2.zip"
    ),
    ("linux", "x64"): (
        "https://github.com/adoptium/temurin17-binaries/releases/download/"
        "jdk-17.0.21.1%2B2/OpenJDK17U-jdk_x64_linux_hotspot_17.0.21.1_2.tar.gz"
    ),
}

_WINDOWS_VENDOR_DIRS = (
    "Eclipse Adoptium",
    "Java",
    "Microsoft",
    "Amazon Corretto",
    "Zulu",
    "BellSoft",
    "Azul",
)


def resolve_java(repo: Path) -> str:
    for candidate in _candidates(repo):
        if candidate.is_file() and _major(candidate) >= 17:
            return str(candidate)
    downloaded = _download_temurin(repo / "tools" / "jdk")
    if _major(downloaded) < 17:
        raise UserFacingError("받은 Java 버전이 너무 낮습니다. Java 17 이상이 필요합니다.")
    return str(downloaded)


def download_urls(system: str, arch: str) -> list[str]:
    """Adoptium API first, then the pinned GitHub release file for that OS."""
    primary = (
        "https://api.adoptium.net/v3/binary/latest/17/ga/"
        f"{system}/{arch}/jdk/hotspot/normal/eclipse?project=jdk"
    )
    urls = [primary]
    pinned = _PINNED_ASSETS.get((system, arch))
    if pinned and pinned not in urls:
        urls.append(pinned)
    return urls


def open_download(url: str, timeout: int = 120):
    """GET ``url``, following redirects, with the User-Agent Cloudflare accepts."""
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    return urlopen(request, timeout=timeout)


def _candidates(repo: Path) -> list[Path]:
    found: list[Path] = []
    forced = os.environ.get("CINEMATIC_JAVA", "").strip().strip('"')
    if forced:
        found.append(Path(forced))
    found.extend(_bundled(repo / "tools" / "jdk"))
    found.extend(_java_home_candidates())
    on_path = shutil.which("java")
    if on_path:
        found.append(Path(on_path))
    found.extend(_installed_javas())
    return found


def _java_home_candidates() -> list[Path]:
    raw = os.environ.get("JAVA_HOME", "").strip().strip('"')
    if not raw:
        return []
    home = Path(raw)
    name = _java_name()
    return [home / "bin" / name, home / name]


def _install_roots() -> list[Path]:
    """Vendor folders such as ``C:\\Program Files\\Eclipse Adoptium``."""
    if os.name != "nt":
        return []
    roots: list[Path] = []
    seen: set[str] = set()
    for key in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        value = os.environ.get(key, "").strip().strip('"')
        if not value:
            continue
        path = Path(value)
        marker = str(path).lower()
        if marker in seen:
            continue
        seen.add(marker)
        roots.append(path)
    for fallback in (r"C:\Program Files", r"C:\Program Files (x86)"):
        path = Path(fallback)
        marker = str(path).lower()
        if marker not in seen:
            seen.add(marker)
            roots.append(path)
    return roots


def _installed_javas(roots: list[Path] | None = None) -> list[Path]:
    if roots is None:
        roots = _install_roots()
    name = _java_name()
    found: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        for vendor in _WINDOWS_VENDOR_DIRS:
            vendor_dir = root / vendor
            if not vendor_dir.is_dir():
                continue
            patterns = (f"bin/{name}", f"*/bin/{name}", f"*/*/bin/{name}")
            for pattern in patterns:
                for candidate in vendor_dir.glob(pattern):
                    resolved = candidate.resolve() if candidate.exists() else candidate
                    if resolved in seen or not candidate.is_file():
                        continue
                    seen.add(resolved)
                    found.append(candidate)
    return found


def _java_name() -> str:
    return "java.exe" if os.name == "nt" else "java"


def _bundled(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(root.glob(f"**/bin/{_java_name()}"))


def _major(path: Path) -> int:
    try:
        proc = subprocess.run(
            [str(path), "-version"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0
    text = (proc.stderr or "") + (proc.stdout or "")
    match = _VERSION_RE.search(text)
    if not match:
        return 0
    return int(match.group(1))


def _platform() -> tuple[str, str]:
    system = "windows" if os.name == "nt" else "linux"
    machine = platform.machine().lower()
    arch = "aarch64" if machine in {"aarch64", "arm64"} else "x64"
    return system, arch


def _download_temurin(dest: Path) -> Path:
    system, arch = _platform()
    urls = download_urls(system, arch)
    if system == "linux" and arch not in {"x64", "aarch64"}:
        raise UserFacingError(_failure_message("이 컴퓨터 종류는 자동 받기를 지원하지 않습니다.", system))
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / ("temurin-jdk.zip" if system == "windows" else "temurin-jdk.tar.gz")
    last_error = "알 수 없는 오류"
    for url in urls:
        try:
            with open_download(url) as response, archive.open("wb") as handle:
                shutil.copyfileobj(response, handle)
            last_error = ""
            break
        except OSError as exc:
            archive.unlink(missing_ok=True)
            last_error = str(exc)
    else:
        raise UserFacingError(_failure_message(last_error, system))
    try:
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(dest)
        else:
            with tarfile.open(archive, "r:gz") as bundle:
                bundle.extractall(dest)
    except (OSError, tarfile.TarError, zipfile.BadZipFile) as exc:
        raise UserFacingError("받은 Java 압축을 풀지 못했습니다. 추출을 다시 시도해 주세요.") from exc
    finally:
        archive.unlink(missing_ok=True)
    found = _bundled(dest)
    for candidate in found:
        try:
            candidate.chmod(candidate.stat().st_mode | 0o755)
        except OSError:
            pass
    if not found:
        raise UserFacingError("Java를 받았지만 실행 파일을 찾지 못했습니다.")
    return found[0]


def _failure_message(detail: str, system: str = "windows") -> str:
    if system == "windows":
        link = TEMURIN_WINDOWS_X64_JDK_PAGE
        package = "Temurin 17 Windows x64 JDK"
    else:
        link = "https://adoptium.net/temurin/releases/?version=17&package=jdk"
        package = "Temurin 17 JDK"
    return (
        f"Java를 자동으로 받지 못했습니다 ({detail}). "
        "이 PC에서 Java 17 이상을 찾지 못했습니다. "
        f"아래 주소에서 {package}를 받아 설치하세요. {link} "
        "설치가 끝나면 검은 창을 닫고 start.bat 을 다시 실행한 다음, 추출을 다시 누르세요. "
        "이미 Java를 설치했다면 start.bat 을 다시 켜야 그 설치를 찾습니다."
    )
