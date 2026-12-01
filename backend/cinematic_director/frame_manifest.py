"""Frame manifest for a later Qwen pass. Phase 3 is not implemented here.

Phase 0 (LM Studio 0.4.29, qwen/qwen3-vl Q4_K_M, context 8192) rejected MP4
input. Eight JPEG frames in one request used about 970 input tokens and returned
a JSON event list. A chunk is that verified size. Chunks do not overlap.
Phase 3 can add overlap when it builds the request. It must send frames and
timestamps, not the MP4.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cinematic_director.time_mapping import FORMULA, replay_time_ms

FRAMES_FORMAT = "ai-cinematic-director.frames"
FRAMES_VERSION = 1
DEFAULT_INTERVAL_MS = 500
DEFAULT_MAX_WIDTH = 640
DEFAULT_MAX_HEIGHT = 360
DEFAULT_FRAMES_PER_CHUNK = 8
MAX_FRAMES = 12000
MIN_INTERVAL_MS = 100
MAX_INTERVAL_MS = 10_000

PHASE0_CHUNK = {
    "model": "qwen/qwen3-vl",
    "quantization": "Q4_K_M",
    "contextLength": 8192,
    "frames": 8,
    "inputTokens": 970,
    "source": "Phase 0 script 06_frames_timeline, LM Studio 0.4.29. MP4 input was rejected.",
}

MANIFEST_NOTE = (
    "분석용으로 뽑은 프레임 목록입니다. ReplayMod 렌더 메타데이터가 아닙니다. "
    "videoTimeMs 는 영상에서 요청한 샘플 시각이고, replayTimeMs 는 시간 맞추기 식으로 계산한 값입니다."
)


def sample_times(duration_ms: int, interval_ms: int) -> list[int]:
    """Sample clock at 0, interval, 2*interval, ... while strictly before duration."""
    if duration_ms <= 0:
        return []
    if interval_ms <= 0:
        raise ValueError("interval_ms must be positive")
    times: list[int] = []
    cursor = 0
    while cursor < duration_ms:
        times.append(cursor)
        cursor += interval_ms
        if len(times) > MAX_FRAMES:
            break
    return times


def build_chunks(frames: list[dict[str, Any]], frames_per_chunk: int) -> list[dict[str, Any]]:
    size = frames_per_chunk if frames_per_chunk > 0 else DEFAULT_FRAMES_PER_CHUNK
    chunks: list[dict[str, Any]] = []
    for start in range(0, len(frames), size):
        group = frames[start : start + size]
        if not group:
            continue
        chunks.append(
            {
                "index": len(chunks),
                "frameStart": group[0]["index"],
                "frameEnd": group[-1]["index"] + 1,
                "count": len(group),
                "videoStartMs": group[0]["videoTimeMs"],
                "videoEndMs": group[-1]["videoTimeMs"],
                "replayStartMs": group[0]["replayTimeMs"],
                "replayEndMs": group[-1]["replayTimeMs"],
            }
        )
    return chunks


def empty_manifest(
    *,
    video_id: str,
    video_sha256: str,
    probe: dict[str, Any],
    interval_ms: int,
    max_width: int,
    max_height: int,
    frames_per_chunk: int,
    mapping: dict[str, Any],
) -> dict[str, Any]:
    return {
        "format": FRAMES_FORMAT,
        "formatVersion": FRAMES_VERSION,
        "notReplayModFormat": True,
        "note": MANIFEST_NOTE,
        "videoId": video_id,
        "videoSha256": video_sha256,
        "probe": {
            "durationMs": probe.get("durationMs"),
            "fps": probe.get("fps"),
            "width": probe.get("width"),
            "height": probe.get("height"),
            "codec": probe.get("codec"),
        },
        "sampling": {
            "intervalMs": interval_ms,
            "fps": round(1000 / interval_ms, 6) if interval_ms else None,
            "maxWidth": max_width,
            "maxHeight": max_height,
            "imageFormat": "jpeg",
            "timestampSource": "sample_clock",
            "timestampNote": (
                "videoTimeMs 는 0부터 간격마다 더한 샘플 시각입니다. "
                "영상 프레임의 PTS를 ReplayMod 시간으로 읽지 않습니다."
            ),
        },
        "chunking": {
            "framesPerChunk": frames_per_chunk,
            "overlapFrames": 0,
            "phase0": PHASE0_CHUNK,
            "phase3": (
                "Phase 3는 chunks 한 묶음(기본 8프레임)과 각 프레임의 videoTimeMs, replayTimeMs 를 "
                "한 요청으로 보냅니다. MP4는 보내지 않습니다. 컨텍스트 8192에서 8프레임은 약 970 입력 토큰이었습니다."
            ),
        },
        "mapping": {
            "offsetMs": mapping.get("offsetMs", 0),
            "speed": mapping.get("speed", 1),
            "method": mapping.get("method", "default"),
            "formula": FORMULA,
        },
        "frames": [],
        "chunks": [],
        "frameCount": 0,
        "plannedFrameCount": 0,
        "complete": False,
    }


def apply_mapping(manifest: dict[str, Any], mapping: dict[str, Any]) -> dict[str, Any]:
    offset = float(mapping.get("offsetMs") or 0)
    speed = float(mapping.get("speed") or 1)
    for frame in manifest.get("frames") or []:
        frame["replayTimeMs"] = replay_time_ms(frame["videoTimeMs"], offset, speed)
    manifest["chunks"] = build_chunks(list(manifest.get("frames") or []), int((manifest.get("chunking") or {}).get("framesPerChunk") or DEFAULT_FRAMES_PER_CHUNK))
    manifest["mapping"] = {
        "offsetMs": mapping.get("offsetMs", 0),
        "speed": mapping.get("speed", 1),
        "method": mapping.get("method", "default"),
        "formula": FORMULA,
    }
    manifest["frameCount"] = len(manifest.get("frames") or [])
    return manifest


def frame_record(index: int, video_time_ms: int, mapping: dict[str, Any], width: int | None, height: int | None) -> dict[str, Any]:
    offset = float(mapping.get("offsetMs") or 0)
    speed = float(mapping.get("speed") or 1)
    return {
        "index": index,
        "file": f"f_{index:06d}.jpg",
        "videoTimeMs": int(video_time_ms),
        "replayTimeMs": replay_time_ms(video_time_ms, offset, speed),
        "width": width,
        "height": height,
    }


def read_manifest(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def saved_frame_ok(manifest: dict[str, Any] | None, frames_dir: Path, index: int, video_time_ms: int) -> bool:
    """True when this sample is already on disk with the same video timestamp."""
    if not manifest:
        return False
    frames = manifest.get("frames") or []
    if index >= len(frames):
        return False
    entry = frames[index]
    if int(entry.get("index", -1)) != index or int(entry.get("videoTimeMs", -1)) != int(video_time_ms):
        return False
    path = frames_dir / str(entry.get("file") or "")
    if not path.is_file() or path.stat().st_size < 32:
        return False
    try:
        with path.open("rb") as handle:
            magic = handle.read(3)
    except OSError:
        return False
    return magic == b"\xff\xd8\xff"
