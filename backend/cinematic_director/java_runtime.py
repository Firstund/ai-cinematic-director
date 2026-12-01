"""Find a Java 17+ runtime, or download a Temurin JRE into tools/jdk.

The Windows user does not install Java. start.bat still opens the app without
it. The first extraction downloads a runtime when none is already on the PC.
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
from urllib.request import urlopen

from cinematic_director.errors import UserFacingError

_VERSION_RE = re.compile(r'version "(?:1\.)?(\d+)')


def resolve_java(repo: Path) -> str:
    forced = os.environ.get("CINEMATIC_JAVA", "").strip()
    candidates: list[Path] = []
    if forced:
        candidates.append(Path(forced))
    candidates.extend(_bundled(repo / "tools" / "jdk"))
    java_home = os.environ.get("JAVA_HOME", "").strip()
    if java_home:
        candidates.append(Path(java_home) / "bin" / _java_name())
    found = shutil.which("java")
    if found:
        candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_file() and _major(candidate) >= 17:
            return str(candidate)
    downloaded = _download_temurin(repo / "tools" / "jdk")
    if _major(downloaded) < 17:
        raise UserFacingError("받은 Java 버전이 너무 낮습니다. Java 17 이상이 필요합니다.")
    return str(downloaded)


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


def _download_temurin(dest: Path) -> Path:
    system = "windows" if os.name == "nt" else "linux"
    machine = platform.machine().lower()
    arch = "aarch64" if machine in {"aarch64", "arm64"} else "x64"
    if system == "linux" and arch not in {"x64", "aarch64"}:
        raise UserFacingError(
            "이 컴퓨터의 Java를 자동으로 받지 못했습니다. "
            "https://adoptium.net/ 에서 Temurin 17 JRE를 설치한 뒤, "
            "명령 창에서 java -version 이 17 이상으로 나오게 하고 다시 추출하세요."
        )
    url = (
        "https://api.adoptium.net/v3/binary/latest/17/ga/"
        f"{system}/{arch}/jre/hotspot/normal/eclipse?project=jdk"
    )
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / ("temurin-jre.zip" if system == "windows" else "temurin-jre.tar.gz")
    try:
        with urlopen(url, timeout=120) as response, archive.open("wb") as handle:
            shutil.copyfileobj(response, handle)
    except OSError as exc:
        raise UserFacingError(
            "Java 런타임을 내려받지 못했습니다. 인터넷에 연결된 뒤 추출을 다시 눌러 주세요. "
            "직접 설치하려면 https://adoptium.net/ 에서 Temurin 17을 받고, "
            "설치할 때 PATH에 추가하세요. 그다음 이 프로그램을 다시 실행합니다. "
            f"({exc})"
        ) from exc
    try:
        if system == "windows":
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
    if not found:
        raise UserFacingError("Java를 받았지만 실행 파일을 찾지 못했습니다.")
    return found[0]
