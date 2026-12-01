"""Extract JPEG frames at exact sample times. Safe to run again.

A finished sample is a file plus a manifest entry with the same videoTimeMs.
The job step has no database checkpoint until every planned frame is written,
so a crash re-runs this function and skips frames that are already saved.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from cinematic_director.errors import JobCancelled, UserFacingError
from cinematic_director.frame_manifest import (
    apply_mapping,
    build_chunks,
    empty_manifest,
    frame_record,
    read_manifest,
    saved_frame_ok,
    write_manifest,
)
from cinematic_director.time_mapping import default_mapping

PRE_ROLL_SEC = 2.0
FRAME_TIMEOUT_SEC = 120


def jpeg_size(path: Path) -> tuple[int, int] | None:
    """Read width and height from a JPEG SOF marker. Returns None if it is not a JPEG."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) < 4 or data[0:2] != b"\xff\xd8":
        return None
    index = 2
    sof = {0xC0, 0xC1, 0xC2}
    while index + 9 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker in sof:
            height = int.from_bytes(data[index + 5 : index + 7], "big")
            width = int.from_bytes(data[index + 7 : index + 9], "big")
            if width > 0 and height > 0:
                return width, height
            return None
        if marker in {0xD8, 0xD9, 0x01} or 0xD0 <= marker <= 0xD7:
            index += 2
            continue
        if index + 4 > len(data):
            break
        length = int.from_bytes(data[index + 2 : index + 4], "big")
        if length < 2:
            break
        index += 2 + length
    return None


def extract_one_frame(
    ffmpeg: str,
    source: Path,
    dest: Path,
    video_time_ms: int,
    max_width: int,
    max_height: int,
    *,
    cancel: Callable[[], bool] | None = None,
) -> tuple[int, int]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    # The suffix has to stay .jpg. ffmpeg refuses an output it cannot classify.
    temporary = dest.with_name(dest.stem + ".partial.jpg")
    temporary.unlink(missing_ok=True)
    seconds = max(0.0, video_time_ms / 1000)
    scale = (
        f"scale=w='min({int(max_width)},iw)':h='min({int(max_height)},ih)'"
        ":force_original_aspect_ratio=decrease:flags=lanczos"
    )
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    if seconds > PRE_ROLL_SEC:
        command += ["-ss", f"{seconds - PRE_ROLL_SEC:.6f}", "-i", str(source), "-ss", f"{PRE_ROLL_SEC:.6f}"]
    else:
        command += ["-i", str(source), "-ss", f"{seconds:.6f}"]
    command += ["-an", "-frames:v", "1", "-vf", scale, "-q:v", "4", str(temporary)]
    try:
        code, _out, err = _run(command, cancel)
    except JobCancelled:
        temporary.unlink(missing_ok=True)
        raise
    if code != 0 or not temporary.is_file():
        temporary.unlink(missing_ok=True)
        tail = (err or "").strip().splitlines()
        detail = tail[-1] if tail else "출력 없음"
        raise UserFacingError(f"{video_time_ms}밀리초 프레임을 뽑지 못했습니다. {detail}")
    size = jpeg_size(temporary)
    if size is None:
        temporary.unlink(missing_ok=True)
        raise UserFacingError(f"{video_time_ms}밀리초 프레임이 그림 파일이 아닙니다.")
    temporary.replace(dest)
    return size


def sample_frames(
    *,
    ffmpeg: str,
    source: Path,
    frames_dir: Path,
    video_id: str,
    video_sha256: str,
    probe: dict[str, Any],
    times_ms: list[int],
    interval_ms: int,
    max_width: int,
    max_height: int,
    frames_per_chunk: int,
    mapping: dict[str, Any] | None,
    cancel: Callable[[], bool] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    mapping = mapping or default_mapping()
    frames_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = frames_dir / "manifest.json"
    manifest = read_manifest(manifest_path)
    if manifest is None or not _same_plan(manifest, interval_ms, max_width, max_height, frames_per_chunk):
        manifest = empty_manifest(
            video_id=video_id,
            video_sha256=video_sha256,
            probe=probe,
            interval_ms=interval_ms,
            max_width=max_width,
            max_height=max_height,
            frames_per_chunk=frames_per_chunk,
            mapping=mapping,
        )
    manifest["plannedFrameCount"] = len(times_ms)
    manifest["complete"] = False
    extracted_now = 0
    total = len(times_ms)
    for index, video_time in enumerate(times_ms):
        if cancel and cancel():
            apply_mapping(manifest, mapping)
            write_manifest(manifest_path, manifest)
            raise JobCancelled()
        if saved_frame_ok(manifest, frames_dir, index, video_time):
            if on_progress:
                on_progress(index + 1, total)
            continue
        width, height = extract_one_frame(
            ffmpeg,
            source,
            frames_dir / f"f_{index:06d}.jpg",
            video_time,
            max_width,
            max_height,
            cancel=cancel,
        )
        record = frame_record(index, video_time, mapping, width, height)
        frames = list(manifest.get("frames") or [])
        if len(frames) == index:
            frames.append(record)
        elif len(frames) > index:
            frames[index] = record
            del frames[index + 1 :]
        else:
            raise UserFacingError("프레임 순서가 끊겼습니다. 처음부터 다시 뽑아 주세요.")
        manifest["frames"] = frames
        manifest["frameCount"] = len(frames)
        apply_mapping(manifest, mapping)
        write_manifest(manifest_path, manifest)
        extracted_now += 1
        _trace(video_time)
        if on_progress:
            on_progress(index + 1, total)
        stop_after = os.environ.get("CINEMATIC_FRAME_STOP_AFTER", "").strip()
        if stop_after.isdigit() and extracted_now >= int(stop_after):
            raise JobCancelled()
    apply_mapping(manifest, mapping)
    manifest["chunks"] = build_chunks(list(manifest.get("frames") or []), frames_per_chunk)
    manifest["complete"] = len(manifest.get("frames") or []) == len(times_ms) and len(times_ms) > 0
    manifest["frameCount"] = len(manifest.get("frames") or [])
    write_manifest(manifest_path, manifest)
    if not manifest["complete"]:
        raise UserFacingError("뽑을 프레임이 없습니다. 영상 길이와 간격을 확인해 주세요.")
    return manifest


def _same_plan(manifest: dict[str, Any], interval_ms: int, max_width: int, max_height: int, frames_per_chunk: int) -> bool:
    sampling = manifest.get("sampling") or {}
    chunking = manifest.get("chunking") or {}
    return (
        int(sampling.get("intervalMs") or 0) == int(interval_ms)
        and int(sampling.get("maxWidth") or 0) == int(max_width)
        and int(sampling.get("maxHeight") or 0) == int(max_height)
        and int(chunking.get("framesPerChunk") or 0) == int(frames_per_chunk)
    )


def _trace(video_time_ms: int) -> None:
    raw = os.environ.get("CINEMATIC_FRAME_TRACE", "").strip()
    if not raw:
        return
    path = Path(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{video_time_ms}\n")


def _run(command: list[str], cancel: Callable[[], bool] | None) -> tuple[int, str, str]:
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    started = time.monotonic()
    while True:
        if cancel and cancel():
            proc.kill()
            proc.communicate()
            raise JobCancelled()
        if proc.poll() is not None:
            out, err = proc.communicate()
            return proc.returncode, out.decode("utf-8", errors="replace"), err.decode("utf-8", errors="replace")
        if time.monotonic() - started > FRAME_TIMEOUT_SEC:
            proc.kill()
            proc.communicate()
            raise UserFacingError("프레임 하나를 뽑는 데 너무 오래 걸립니다. 영상 파일을 확인해 주세요.")
        time.sleep(0.05)
