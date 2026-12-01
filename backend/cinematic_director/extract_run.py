"""Call the ReplayStudio extractor on a project copy and cache the JSON.

The original .mcpr path is never placed on the command line.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from cinematic_director.config import repo_root
from cinematic_director.errors import JobCancelled, UserFacingError
from cinematic_director.java_runtime import resolve_java

EXTRACTOR_VERSION = "1"
FORMAT = "ai-cinematic-director.extraction"


def cache_dir(workspace: Path, sha256: str) -> Path:
    return workspace / "extractions" / f"{sha256}-{EXTRACTOR_VERSION}"


def command_for(copy: Path, output: Path) -> list[str]:
    override = os.environ.get("CINEMATIC_EXTRACT_COMMAND", "").strip()
    if override:
        return [sys.executable, override, "--input", str(copy), "--output", str(output)]
    root = repo_root()
    java = resolve_java(root)
    own = root / "extractor" / "dist" / "cinematic-extract.jar"
    lib = root / "extractor" / "dist" / "libs"
    jars = [own, *sorted(lib.glob("*.jar"))]
    if not own.is_file() or not jars[1:]:
        raise UserFacingError(
            "추출 프로그램이 설치 폴더에 없습니다. 저장소를 다시 받은 뒤 start.bat 을 실행해 주세요."
        )
    return [
        java,
        "-Xmx2g",
        "-cp",
        os.pathsep.join(str(jar) for jar in jars),
        "extract.Extract",
        "--input",
        str(copy),
        "--output",
        str(output),
        "--entities",
        str(root / "extractor" / "data" / "entities.json"),
        "--sounds",
        str(root / "extractor" / "data" / "sounds.json"),
    ]


def cache_is_valid(path: Path, sha256: str) -> bool:
    manifest_path = path / "manifest.json"
    if not manifest_path.is_file() or not (path / "players.json").is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    return (
        manifest.get("format") == FORMAT
        and manifest.get("notReplayModFormat") is True
        and manifest.get("extractorVersion") == EXTRACTOR_VERSION
        and manifest.get("inputSha256") == sha256
        and manifest.get("errorCount") == 0
    )


def run_extractor(ctx: Any, copy: Path, sha256: str, workspace: Path, *, ignore_cache: bool) -> dict[str, Any]:
    dest = cache_dir(workspace, sha256)
    try:
        dest.resolve().relative_to(workspace.resolve())
    except ValueError as exc:
        raise UserFacingError("추출 결과 폴더가 프로젝트 밖을 가리킵니다. 원본은 수정하지 않았습니다.") from exc
    if ignore_cache and dest.exists():
        shutil.rmtree(dest)
    if cache_is_valid(dest, sha256):
        ctx.log("info", "같은 복사본을 이미 읽어 두었습니다. 저장된 결과를 사용합니다.")
        ctx.detail("저장된 추출 결과를 사용합니다.")
        return {"output_dir": str(dest), "cached": True, "sha256": sha256}

    partial = dest.with_name(dest.name + ".partial")
    if partial.exists():
        shutil.rmtree(partial)
    partial.mkdir(parents=True)
    command = command_for(copy, partial)
    if str(copy) not in command:
        raise UserFacingError("추출 명령이 복사본을 가리키지 않습니다. 실행하지 않았습니다.")
    ctx.log("info", "ReplayStudio로 복사본을 읽습니다. 원본 파일은 열지 않습니다.")
    ctx.detail("리플레이 패킷을 읽는 중…")
    proc = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    lines: queue.Queue[str | None] = queue.Queue()
    stderr_parts: list[str] = []

    def _read_stdout() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    def _read_stderr() -> None:
        assert proc.stderr is not None
        stderr_parts.append(proc.stderr.read())

    threading.Thread(target=_read_stdout, daemon=True).start()
    threading.Thread(target=_read_stderr, daemon=True).start()
    logged_packets = 0
    try:
        while True:
            if ctx.cancelled():
                proc.kill()
                raise JobCancelled()
            try:
                line = lines.get(timeout=0.2)
            except queue.Empty:
                if proc.poll() is not None and lines.empty():
                    break
                continue
            if line is None:
                break
            logged_packets = _handle_line(ctx, line, logged_packets)
        code = proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
    stderr = "".join(stderr_parts)
    (partial / "java-stderr.log").write_text(stderr, encoding="utf-8")
    if code != 0:
        tail = "\n".join(stderr.splitlines()[-8:])
        shutil.rmtree(partial, ignore_errors=True)
        message = "리플레이를 읽지 못했습니다. 원본 파일은 수정하지 않았습니다."
        if tail:
            message = message + " " + tail
        raise UserFacingError(message)
    if not cache_is_valid(partial, sha256):
        shutil.rmtree(partial, ignore_errors=True)
        raise UserFacingError("추출 결과가 복사본 해시와 맞지 않습니다. 원본은 수정하지 않았습니다.")
    if dest.exists():
        shutil.rmtree(dest)
    partial.rename(dest)
    if "Protocol1_12_2To1_13" in stderr:
        ctx.log("info", "ViaVersion 시작 로그가 있습니다. 1.21.1을 읽는 데는 영향이 없습니다.")
    ctx.log("info", "추출 결과를 저장했습니다.")
    ctx.detail("추출 결과를 저장했습니다.")
    return {"output_dir": str(dest), "cached": False, "sha256": sha256}


def _handle_line(ctx: Any, line: str, logged_packets: int) -> int:
    text = line.strip()
    if not text:
        return logged_packets
    try:
        event = json.loads(text)
    except json.JSONDecodeError:
        ctx.log("warning", text[:500])
        return logged_packets
    if not isinstance(event, dict):
        return logged_packets
    kind = event.get("event")
    if kind == "progress":
        packets = int(event.get("packets") or 0)
        moment = int(event.get("packetTimeMs") or 0)
        if moment > 0:
            detail = f"패킷 {packets:,}개 · 재생 시각 {moment / 1000:.1f}초"
        else:
            detail = f"패킷 {packets:,}개 · 시각 0 (초기 상태, 재생 사건이 아님)"
        ctx.detail(detail)
        if packets - logged_packets >= 100000:
            ctx.log("info", detail)
            return packets
    elif kind == "done":
        ctx.log(
            "info",
            f"패킷 {int(event.get('packets') or 0):,}개를 읽었습니다. 오류 {int(event.get('errors') or 0)}건.",
        )
    return logged_packets
