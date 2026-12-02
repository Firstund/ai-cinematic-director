"""Copy an analysis MP4 into the project and read it with ffprobe.

The original file is opened only through copy_readonly (mode ``rb``). Probe and
later frame extraction use the copy. format.tags are stored and not interpreted.
"""

from __future__ import annotations

from pathlib import Path

from cinematic_director.config import repo_root
from cinematic_director.db import new_id
from cinematic_director.errors import JobCancelled, UserFacingError
from cinematic_director.ffmpeg_runtime import resolve_ffmpeg
from cinematic_director.probe_video import probe_file
from cinematic_director.replay_files import copy_readonly, normalize_entered_path
from cinematic_director.sync_view import mapping_path
from cinematic_director.time_mapping import default_mapping, write_mapping_file


class _StatSource:
    name = "stat_source"
    label = "원본 영상 확인"

    def run(self, ctx) -> dict:
        entered = normalize_entered_path(str(ctx.payload.get("source_path", "")))
        if not entered:
            raise UserFacingError("영상 파일 경로가 없습니다.")
        path = Path(entered)
        if not path.is_absolute():
            path = (Path.cwd() / path).resolve()
        else:
            path = path.resolve()
        if not path.exists():
            raise UserFacingError(f"파일을 찾지 못했습니다: {path}")
        if not path.is_file():
            raise UserFacingError("그 경로는 파일이 아닙니다.")
        if path.suffix.lower() != ".mp4":
            raise UserFacingError("분석 영상은 MP4 파일만 가져옵니다. Replay Mod로 만든 영상을 선택해 주세요.")
        replay_id = ctx.payload.get("replay_id") or None
        if replay_id:
            replays = ctx.db.replay_list(ctx.project_id)
            if not any(item["id"] == replay_id for item in replays):
                raise UserFacingError("연결할 리플레이를 이 프로젝트에서 찾지 못했습니다.")
        ctx.log("info", f"원본 영상을 확인했습니다. 이 파일은 읽기만 합니다: {path}")
        return {
            "entered_path": entered,
            "original_path": str(path),
            "original_filename": path.name,
            "size_bytes": path.stat().st_size,
            "replay_id": replay_id,
        }


class _CopyAndHash:
    name = "copy_and_hash"
    label = "영상 복사"

    def run(self, ctx) -> dict:
        previous = _previous(ctx, "stat_source")
        src = Path(previous["original_path"])
        video_id = str(ctx.payload["video_id"])
        dst = ctx.workspace / "videos" / video_id / "source.mp4"
        try:
            dst.resolve().relative_to(ctx.workspace.resolve())
        except ValueError as exc:
            raise UserFacingError("복사본 경로가 프로젝트 폴더 밖입니다. 원본은 수정하지 않았습니다.") from exc
        ctx.log("info", "프로젝트 폴더에 영상 복사본을 만듭니다. 원본 파일은 수정하지 않습니다.")
        last_logged = 0

        def on_progress(written: int) -> None:
            nonlocal last_logged
            if ctx.cancelled():
                raise JobCancelled()
            if written - last_logged >= 50 * 1024 * 1024:
                ctx.log("info", f"복사 중… {written}바이트")
                last_logged = written

        digest = copy_readonly(src, dst, on_progress)
        ctx.log("info", f"복사를 마쳤습니다. sha256={digest}")
        return {"copy_path": str(dst), "sha256": digest, "size_bytes": dst.stat().st_size}


class _Probe:
    name = "probe"
    label = "영상 정보 읽기"

    def run(self, ctx) -> dict:
        copied = _previous(ctx, "copy_and_hash")
        tools = resolve_ffmpeg(repo_root())
        ctx.log("info", f"ffprobe 로 길이, 초당 프레임, 해상도를 읽습니다. ({tools.source})")
        probe = probe_file(tools.ffprobe, Path(copied["copy_path"]))
        fps = probe.get("fps")
        fps_text = f"{fps:g}" if isinstance(fps, (int, float)) else "알 수 없음"
        ctx.log(
            "info",
            f"길이 {probe['durationMs']}밀리초, {probe['width']}×{probe['height']}, 초당 {fps_text}프레임.",
        )
        if probe.get("formatTags"):
            ctx.log("info", "파일에 붙은 태그가 있습니다. 시간 맞추기에는 쓰지 않고 그대로 보여 줍니다.")
        return {"probe": probe}


class _SaveRecord:
    name = "save_record"
    label = "영상 기록 저장"

    def run(self, ctx) -> dict:
        stat = _previous(ctx, "stat_source")
        copied = _previous(ctx, "copy_and_hash")
        probed = _previous(ctx, "probe")
        video_id = str(ctx.payload["video_id"])
        mapping = default_mapping(replay_id=stat.get("replay_id"))
        write_mapping_file(mapping_path(ctx.workspace, video_id), mapping)
        ctx.db.video_upsert(
            {
                "id": video_id,
                "project_id": ctx.project_id,
                "replay_id": stat.get("replay_id"),
                "job_id": ctx.job_id,
                "original_path": stat["original_path"],
                "entered_path": stat["entered_path"],
                "original_filename": stat["original_filename"],
                "copy_path": copied["copy_path"],
                "sha256": copied["sha256"],
                "size_bytes": copied["size_bytes"],
                "probe": probed["probe"],
            }
        )
        ctx.db.mapping_upsert(video_id, ctx.project_id, mapping)
        ctx.detail("분석 영상을 프로젝트에 넣었습니다. 시작 차이는 0, 배속은 1입니다.")
        return {
            "video_id": video_id,
            "sha256": copied["sha256"],
            "durationMs": probed["probe"]["durationMs"],
            "width": probed["probe"]["width"],
            "height": probed["probe"]["height"],
            "fps": probed["probe"].get("fps"),
            "replay_id": stat.get("replay_id"),
        }


class VideoImportJob:
    job_type = "video_import"
    label = "분석 영상 가져오기"
    summary = (
        "Replay Mod로 만들어 둔 MP4를 프로젝트 폴더에 복사하고, ffprobe로 길이, 초당 프레임, 해상도를 읽습니다. "
        "원본 파일은 수정하지 않습니다. 자동 렌더링은 하지 않습니다."
    )

    def steps(self, payload: dict) -> list:
        del payload
        return [_StatSource(), _CopyAndHash(), _Probe(), _SaveRecord()]


def _previous(ctx, step_name: str) -> dict:
    for item in ctx.db.checkpoints(ctx.job_id):
        if item["step_name"] == step_name:
            return item["state"]
    raise UserFacingError(f"앞 단계({step_name})의 기록이 없습니다. 이어서 실행해 보세요.")
