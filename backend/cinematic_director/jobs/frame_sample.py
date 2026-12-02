"""Sample frames from the project copy. Checkpointed per step, resumable inside the sample step."""

from __future__ import annotations

from pathlib import Path

from cinematic_director.config import repo_root
from cinematic_director.db import new_id
from cinematic_director.errors import UserFacingError
from cinematic_director.ffmpeg_runtime import resolve_ffmpeg
from cinematic_director.frame_manifest import (
    DEFAULT_FRAMES_PER_CHUNK,
    DEFAULT_INTERVAL_MS,
    DEFAULT_MAX_HEIGHT,
    DEFAULT_MAX_WIDTH,
    MAX_FRAMES,
    MAX_INTERVAL_MS,
    MIN_INTERVAL_MS,
    sample_times,
)
from cinematic_director.frame_sample import sample_frames
from cinematic_director.replay_files import sha256_file
from cinematic_director.sync_view import frames_dir


def sampling_settings(payload: dict) -> dict:
    interval = payload.get("interval_ms")
    fps = payload.get("fps")
    if interval is None and fps is not None:
        try:
            fps_value = float(fps)
        except (TypeError, ValueError) as exc:
            raise UserFacingError("초당 프레임 수는 숫자여야 합니다.") from exc
        if fps_value <= 0:
            raise UserFacingError("초당 프레임 수는 0보다 커야 합니다.")
        interval = int(round(1000 / fps_value))
    if interval is None:
        interval = DEFAULT_INTERVAL_MS
    try:
        interval = int(interval)
    except (TypeError, ValueError) as exc:
        raise UserFacingError("프레임 간격은 밀리초 숫자여야 합니다.") from exc
    if not (MIN_INTERVAL_MS <= interval <= MAX_INTERVAL_MS):
        raise UserFacingError("프레임 간격은 0.1초에서 10초 사이로 해 주세요.")
    max_width = _bounded(payload.get("max_width"), DEFAULT_MAX_WIDTH, "가로")
    max_height = _bounded(payload.get("max_height"), DEFAULT_MAX_HEIGHT, "세로")
    chunk_raw = payload.get("frames_per_chunk", DEFAULT_FRAMES_PER_CHUNK)
    try:
        chunk = int(chunk_raw)
    except (TypeError, ValueError) as exc:
        raise UserFacingError("한 묶음 프레임 수는 숫자여야 합니다.") from exc
    if not (1 <= chunk <= 16):
        raise UserFacingError("한 묶음 프레임 수는 1에서 16 사이로 해 주세요. 기본은 8입니다.")
    return {
        "interval_ms": interval,
        "max_width": max_width,
        "max_height": max_height,
        "frames_per_chunk": chunk,
        "interval_was_explicit": payload.get("interval_ms") is not None,
        "fps": fps,
    }


def _bounded(raw, default: int, label: str) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise UserFacingError(f"최대 {label}는 숫자여야 합니다.") from exc
    if not (160 <= value <= 1280):
        raise UserFacingError(f"최대 {label}는 160에서 1280 사이로 해 주세요.")
    return value


class _ResolveVideo:
    name = "resolve_video"
    label = "영상 복사본 확인"

    def run(self, ctx) -> dict:
        video = _video(ctx)
        copy = Path(video["copy_path"]).resolve()
        workspace = ctx.workspace.resolve()
        try:
            copy.relative_to(workspace)
        except ValueError as exc:
            raise UserFacingError("영상 복사본이 프로젝트 폴더 밖에 있습니다. 원본은 열지 않았습니다.") from exc
        original = Path(video["original_path"]).resolve()
        if copy == original:
            raise UserFacingError("복사본 경로가 원본과 같습니다. 원본은 열지 않았습니다.")
        digest = sha256_file(copy)
        if digest != video["sha256"]:
            raise UserFacingError("영상 복사본 해시가 가져올 때와 다릅니다. 원본은 열지 않았습니다.")
        settings = sampling_settings(ctx.payload)
        ctx.log("info", f"복사본을 확인했습니다. sha256={digest}")
        return {
            "video_id": video["id"],
            "copy_path": str(copy),
            "sha256": digest,
            "probe": video["probe"],
            "replay_id": video.get("replay_id"),
            **settings,
        }


class _Prepare:
    name = "prepare_samples"
    label = "프레임 계획"

    def run(self, ctx) -> dict:
        previous = _previous(ctx, "resolve_video")
        duration = int((previous.get("probe") or {}).get("durationMs") or 0)
        times = sample_times(duration, int(previous["interval_ms"]))
        if not times:
            raise UserFacingError("뽑을 프레임이 없습니다. 영상 길이가 너무 짧습니다.")
        if len(times) > MAX_FRAMES:
            raise UserFacingError(
                f"프레임이 {len(times)}장입니다. {MAX_FRAMES}장을 넘지 않게 간격을 늘려 주세요."
            )
        folder = frames_dir(ctx.workspace, previous["video_id"])
        if folder.exists():
            import shutil

            shutil.rmtree(folder)
        folder.mkdir(parents=True, exist_ok=True)
        ctx.log(
            "info",
            f"{len(times)}장을 {previous['interval_ms']}밀리초 간격으로 뽑습니다. "
            f"한 묶음은 {previous['frames_per_chunk']}장입니다.",
        )
        if previous.get("fps") is not None and previous.get("interval_was_explicit"):
            ctx.log("info", "간격과 초당 프레임을 같이 받아서, 간격(밀리초)을 사용합니다.")
        return {**previous, "times_ms": times, "frames_dir": str(folder)}


class _Sample:
    name = "sample_frames"
    label = "프레임 뽑기"

    def run(self, ctx) -> dict:
        plan = _previous(ctx, "prepare_samples")
        tools = resolve_ffmpeg(repo_root())
        mapping = ctx.db.mapping_get(plan["video_id"])
        if mapping is None:
            from cinematic_director.time_mapping import default_mapping

            mapping = default_mapping(replay_id=plan.get("replay_id"))
        ctx.log("info", f"FFmpeg로 프레임을 뽑습니다. ({tools.source})")
        total = len(plan["times_ms"])

        def on_progress(done: int, planned: int) -> None:
            ctx.report(done, planned, f"{done}/{planned}장")

        manifest = sample_frames(
            ffmpeg=tools.ffmpeg,
            source=Path(plan["copy_path"]),
            frames_dir=Path(plan["frames_dir"]),
            video_id=plan["video_id"],
            video_sha256=plan["sha256"],
            probe=plan["probe"],
            times_ms=list(plan["times_ms"]),
            interval_ms=int(plan["interval_ms"]),
            max_width=int(plan["max_width"]),
            max_height=int(plan["max_height"]),
            frames_per_chunk=int(plan["frames_per_chunk"]),
            mapping=mapping,
            cancel=ctx.cancelled,
            on_progress=on_progress,
        )
        ctx.log("info", f"프레임 {manifest['frameCount']}장을 저장했습니다.")
        return {
            "video_id": plan["video_id"],
            "frames_dir": plan["frames_dir"],
            "frame_count": manifest["frameCount"],
            "chunk_count": len(manifest.get("chunks") or []),
            "complete": True,
            "planned": total,
        }


class _SaveIndex:
    name = "save_index"
    label = "프레임 목록 저장"

    def run(self, ctx) -> dict:
        sampled = _previous(ctx, "sample_frames")
        manifest_path = Path(sampled["frames_dir"]) / "manifest.json"
        if not manifest_path.is_file():
            raise UserFacingError("프레임 목록 파일을 찾지 못했습니다.")
        ctx.db.frame_set_insert(
            new_id(),
            ctx.project_id,
            sampled["video_id"],
            ctx.job_id,
            str(manifest_path),
        )
        ctx.detail(f"프레임 {sampled['frame_count']}장, 묶음 {sampled['chunk_count']}개")
        return {
            "video_id": sampled["video_id"],
            "frame_count": sampled["frame_count"],
            "chunk_count": sampled["chunk_count"],
            "manifest_path": str(manifest_path),
        }


class FrameSampleJob:
    job_type = "ffmpeg_extract_frames"
    label = "프레임 뽑기"
    summary = (
        "분석 영상 복사본에서 일정한 간격으로 프레임을 뽑습니다. "
        "각 프레임에 영상 시각과 리플레이 시각을 적고, 8장씩 묶습니다. "
        "Phase 0에서 MP4를 LM Studio에 직접 넣는 경로는 거절되었습니다. 이 단계는 모델을 호출하지 않습니다."
    )

    def steps(self, payload: dict) -> list:
        del payload
        return [_ResolveVideo(), _Prepare(), _Sample(), _SaveIndex()]


def _video(ctx) -> dict:
    videos = ctx.db.video_list(ctx.project_id)
    video_id = ctx.payload.get("video_id")
    if video_id:
        video = next((item for item in videos if item["id"] == video_id), None)
        if video is None:
            raise UserFacingError("그 영상이 이 프로젝트에 없습니다.")
        return video
    if len(videos) == 1:
        return videos[0]
    if not videos:
        raise UserFacingError("먼저 분석 영상을 가져와 주세요.")
    raise UserFacingError("영상이 여러 개입니다. 어느 파일인지 지정해 주세요.")


def _previous(ctx, step_name: str) -> dict:
    for item in ctx.db.checkpoints(ctx.job_id):
        if item["step_name"] == step_name:
            return item["state"]
    raise UserFacingError(f"앞 단계({step_name})의 기록이 없습니다. 이어서 실행해 보세요.")
