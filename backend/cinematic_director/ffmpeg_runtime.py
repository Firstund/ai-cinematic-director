"""Find ffmpeg and ffprobe, or download a pinned LGPL Windows build into tools/ffmpeg.

FFmpeg is invoked as a separate program. It is not linked into this app and it is
not committed. The build is the BtbN / FFmpeg-Builds LGPL static zip (no GPL-only
libraries). GitHub and some CDNs reject Python's default ``Python-urllib`` user
agent, so the download sends a browser-like User-Agent and follows redirects.
If the rolling "latest" file fails, a pinned release file is tried next.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.request import Request, urlopen

from cinematic_director.errors import UserFacingError

# A browser-like agent. ``Python-urllib/3.x`` is rejected by some download hosts.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

MANUAL_INSTALL_PAGE = "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/latest"

# Rolling release-branch builds. The file name stays put; the bytes can move.
_LATEST = {
    ("windows", "x64"): (
        "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/latest/"
        "ffmpeg-n8.1-latest-win64-lgpl-8.1.zip"
    ),
    ("linux", "x64"): (
        "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/latest/"
        "ffmpeg-n8.1-latest-linux64-lgpl-8.1.tar.xz"
    ),
}

# Pinned 2026-07-31 autobuild (n7.1.5). Used only when the latest URL fails.
_PINNED = {
    ("windows", "x64"): (
        "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/"
        "autobuild-2026-07-31-14-10/ffmpeg-n7.1.5-12-g1fdbca85aa-win64-lgpl-7.1.zip"
    ),
    ("linux", "x64"): (
        "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/"
        "autobuild-2026-07-31-14-10/ffmpeg-n7.1.5-12-g1fdbca85aa-linux64-lgpl-7.1.tar.xz"
    ),
}

_WINDOWS_VENDOR_DIRS = ("ffmpeg", "FFmpeg", "gyan", "Gyan")


@dataclass(frozen=True)
class FFmpegTools:
    ffmpeg: str
    ffprobe: str
    source: str


def download_urls(system: str, arch: str) -> list[str]:
    """Latest LGPL build first, then the pinned release for that OS."""
    urls: list[str] = []
    for table in (_LATEST, _PINNED):
        url = table.get((system, arch))
        if url and url not in urls:
            urls.append(url)
    return urls


def open_download(url: str, timeout: int = 180):
    """GET ``url``, following redirects, with a browser-like User-Agent."""
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    return urlopen(request, timeout=timeout)


def resolve_ffmpeg(repo: Path) -> FFmpegTools:
    for candidate in _ffmpeg_candidates(repo):
        probe = _sibling_probe(candidate)
        if probe is None:
            continue
        if _runs(candidate, "ffmpeg") and _runs(probe, "ffprobe"):
            source = "env" if _is_env(candidate) else ("bundled" if _is_bundled(repo, candidate) else "path")
            return FFmpegTools(str(candidate), str(probe), source)
    downloaded = _download_ffmpeg(repo / "tools" / "ffmpeg")
    return downloaded


def _is_env(path: Path) -> bool:
    raw = os.environ.get("CINEMATIC_FFMPEG", "").strip().strip('"')
    return bool(raw) and Path(raw) == path


def _is_bundled(repo: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to((repo / "tools" / "ffmpeg").resolve())
        return True
    except ValueError:
        return False


def _ffmpeg_candidates(repo: Path) -> list[Path]:
    found: list[Path] = []
    forced = os.environ.get("CINEMATIC_FFMPEG", "").strip().strip('"')
    if forced:
        found.append(Path(forced))
    found.extend(_bundled_bins(repo / "tools" / "ffmpeg", _ffmpeg_name()))
    on_path = shutil.which(_ffmpeg_name())
    if on_path:
        found.append(Path(on_path))
    found.extend(_installed_windows())
    return found


def _ffmpeg_name() -> str:
    return "ffmpeg.exe" if os.name == "nt" else "ffmpeg"


def _probe_name() -> str:
    return "ffprobe.exe" if os.name == "nt" else "ffprobe"


def _sibling_probe(ffmpeg: Path) -> Path | None:
    forced = os.environ.get("CINEMATIC_FFPROBE", "").strip().strip('"')
    if forced:
        return Path(forced)
    sibling = ffmpeg.with_name(_probe_name())
    if sibling.is_file():
        return sibling
    found = shutil.which(_probe_name())
    if found:
        return Path(found)
    return None


def _bundled_bins(root: Path, name: str) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(path for path in root.glob(f"**/{name}") if path.is_file())


def _installed_windows() -> list[Path]:
    if os.name != "nt":
        return []
    roots: list[Path] = []
    for key in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA"):
        value = os.environ.get(key, "").strip().strip('"')
        if value:
            roots.append(Path(value))
    found: list[Path] = []
    seen: set[Path] = set()
    name = _ffmpeg_name()
    for root in roots:
        for vendor in _WINDOWS_VENDOR_DIRS:
            vendor_dir = root / vendor
            if not vendor_dir.is_dir():
                continue
            for pattern in (f"bin/{name}", f"*/bin/{name}"):
                for candidate in vendor_dir.glob(pattern):
                    if not candidate.is_file() or candidate in seen:
                        continue
                    seen.add(candidate)
                    found.append(candidate)
    plain = Path(r"C:\ffmpeg\bin") / name
    if plain.is_file() and plain not in seen:
        found.append(plain)
    return found


def _runs(path: Path, kind: str) -> bool:
    if not path.is_file():
        return False
    try:
        proc = subprocess.run(
            [str(path), "-version"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    text = ((proc.stdout or "") + (proc.stderr or "")).lower()
    return proc.returncode == 0 and f"{kind} version" in text


def _platform() -> tuple[str, str]:
    system = "windows" if os.name == "nt" else "linux"
    machine = platform.machine().lower()
    arch = "aarch64" if machine in {"aarch64", "arm64"} else "x64"
    return system, arch


def _download_ffmpeg(dest: Path) -> FFmpegTools:
    system, arch = _platform()
    urls = download_urls(system, arch)
    if not urls:
        raise UserFacingError(_failure_message("이 컴퓨터 종류는 자동 받기를 지원하지 않습니다.", system))
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / ("ffmpeg-lgpl.zip" if system == "windows" else "ffmpeg-lgpl.tar.xz")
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
            _safe_extract_zip(archive, dest)
        else:
            _safe_extract_tar(archive, dest)
    except (OSError, tarfile.TarError, zipfile.BadZipFile) as exc:
        raise UserFacingError("받은 FFmpeg 압축을 풀지 못했습니다. 프레임 뽑기를 다시 시도해 주세요.") from exc
    finally:
        archive.unlink(missing_ok=True)
    bins = _bundled_bins(dest, _ffmpeg_name())
    for candidate in bins:
        probe = candidate.with_name(_probe_name())
        for program in (candidate, probe):
            if program.is_file():
                try:
                    program.chmod(program.stat().st_mode | 0o755)
                except OSError:
                    pass
        if probe.is_file() and _runs(candidate, "ffmpeg") and _runs(probe, "ffprobe"):
            return FFmpegTools(str(candidate), str(probe), "downloaded")
    raise UserFacingError("FFmpeg를 받았지만 실행 파일을 찾지 못했습니다.")


def _safe_extract_zip(archive: Path, dest: Path) -> None:
    root = dest.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            target = (root / info.filename).resolve()
            if target != root and root not in target.parents:
                raise UserFacingError("받은 FFmpeg 압축의 경로가 이상합니다. 압축을 풀지 않았습니다.")
        bundle.extractall(root)


def _safe_extract_tar(archive: Path, dest: Path) -> None:
    root = dest.resolve()
    with tarfile.open(archive, "r:xz") as bundle:
        for info in bundle.getmembers():
            target = (root / info.name).resolve()
            if target != root and root not in target.parents:
                raise UserFacingError("받은 FFmpeg 압축의 경로가 이상합니다. 압축을 풀지 않았습니다.")
            if info.issym() or info.islnk():
                raise UserFacingError("받은 FFmpeg 압축에 링크가 있습니다. 압축을 풀지 않았습니다.")
        bundle.extractall(root)


def _failure_message(detail: str, system: str = "windows") -> str:
    if system == "windows":
        package = "Windows x64 LGPL 정적 빌드 (이름에 win64-lgpl 이 있고 shared 가 없는 zip)"
    else:
        package = "Linux x64 LGPL 정적 빌드 (이름에 linux64-lgpl 이 있고 shared 가 없는 tar.xz)"
    return (
        f"FFmpeg를 자동으로 받지 못했습니다 ({detail}). "
        "이 PC에서 ffmpeg와 ffprobe를 찾지 못했습니다. "
        f"아래 주소에서 {package}를 받아 주세요. {MANUAL_INSTALL_PAGE} "
        "압축을 풀고 bin 폴더를 PATH에 넣은 뒤, 검은 창을 닫고 start.bat 을 다시 실행하세요. "
        "이미 FFmpeg를 설치했다면 start.bat 을 다시 켜야 그 설치를 찾습니다."
    )
