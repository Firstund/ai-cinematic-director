import json
from pathlib import Path

from cinematic_director.frame_manifest import (
    DEFAULT_FRAMES_PER_CHUNK,
    PHASE0_CHUNK,
    apply_mapping,
    build_chunks,
    empty_manifest,
    frame_record,
    sample_times,
    saved_frame_ok,
    write_manifest,
)


def test_sample_clock_is_exact_and_stops_before_the_duration():
    times = sample_times(4000, 500)
    assert times == [0, 500, 1000, 1500, 2000, 2500, 3000, 3500]
    assert sample_times(0, 500) == []
    assert sample_times(500, 500) == [0]


def test_chunks_follow_the_phase0_eight_frame_size():
    mapping = {"offsetMs": 100, "speed": 1, "method": "offset"}
    frames = [frame_record(index, index * 500, mapping, 320, 180) for index in range(9)]
    chunks = build_chunks(frames, DEFAULT_FRAMES_PER_CHUNK)
    assert DEFAULT_FRAMES_PER_CHUNK == 8
    assert PHASE0_CHUNK["inputTokens"] == 970
    assert PHASE0_CHUNK["contextLength"] == 8192
    assert [item["count"] for item in chunks] == [8, 1]
    assert chunks[0]["videoStartMs"] == 0
    assert chunks[0]["videoEndMs"] == 3500
    assert chunks[0]["replayStartMs"] == 100
    assert chunks[0]["replayEndMs"] == 3600
    assert chunks[0]["frameEnd"] == 8


def test_apply_mapping_restamps_frames_without_touching_files(tmp_path: Path):
    manifest = empty_manifest(
        video_id="video",
        video_sha256="abc",
        probe={"durationMs": 4000, "fps": 10, "width": 320, "height": 180, "codec": "h264"},
        interval_ms=500,
        max_width=640,
        max_height=360,
        frames_per_chunk=8,
        mapping={"offsetMs": 0, "speed": 1, "method": "default"},
    )
    manifest["frames"] = [frame_record(0, 0, manifest["mapping"], 320, 180), frame_record(1, 500, manifest["mapping"], 320, 180)]
    apply_mapping(manifest, {"offsetMs": -250, "speed": 2, "method": "two_point"})
    assert manifest["frames"][1]["videoTimeMs"] == 500
    assert manifest["frames"][1]["replayTimeMs"] == 750
    assert manifest["chunks"][0]["replayEndMs"] == 750
    assert manifest["mapping"]["formula"].startswith("replay_time_ms")
    path = tmp_path / "manifest.json"
    write_manifest(path, manifest)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["format"] == "ai-cinematic-director.frames"
    assert saved["notReplayModFormat"] is True
    assert saved["chunking"]["overlapFrames"] == 0
    assert "MP4" in saved["chunking"]["phase3"]


def test_saved_frame_is_reused_only_when_the_timestamp_matches(tmp_path: Path):
    frame = tmp_path / "f_000000.jpg"
    frame.write_bytes(b"\xff\xd8\xff" + b"\x00" * 40)
    manifest = {"frames": [{"index": 0, "file": "f_000000.jpg", "videoTimeMs": 0}]}
    assert saved_frame_ok(manifest, tmp_path, 0, 0) is True
    assert saved_frame_ok(manifest, tmp_path, 0, 500) is False
    assert saved_frame_ok(manifest, tmp_path, 1, 500) is False
    frame.write_bytes(b"not a jpeg" + b"\x00" * 40)
    assert saved_frame_ok(manifest, tmp_path, 0, 0) is False
