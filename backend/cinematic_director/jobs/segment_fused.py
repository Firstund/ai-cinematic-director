"""Segment a replay from event candidates and visual change, then optional VLM checks.

The model id and the segmentation settings are read when the step runs, not from
an old checkpoint. Locked sections are left in place by apply_fused_sections.
"""

from __future__ import annotations

from cinematic_director.config import repo_root
from cinematic_director.errors import UserFacingError
from cinematic_director.ffmpeg_runtime import resolve_ffmpeg
from cinematic_director.jobs.qwen_analyze import current_lm_target
from cinematic_director.segment_fuse import run_fused_segmentation, segment_settings_from_db


class _Prepare:
    name = "prepare"
    label = "나누기 준비"

    def run(self, ctx) -> dict:
        replay_id = ctx.payload.get("replay_id")
        if not isinstance(replay_id, str) or not replay_id:
            raise UserFacingError("어떤 리플레이를 나눌지 정해야 합니다.")
        if ctx.db.extraction_latest(ctx.project_id, replay_id) is None:
            raise UserFacingError("아직 추출 결과가 없습니다. 먼저 플레이어와 사건을 추출하세요.", code="no_extraction")
        ctx.log("info", "게임 기록은 경계 후보로만 쓰고, 프레임이 있으면 화면 변화와 합칩니다.")
        return {"replay_id": replay_id}


class _Fuse:
    name = "fuse"
    label = "경계 합치기"

    def run(self, ctx) -> dict:
        prepared = _previous(ctx, "prepare")
        settings = segment_settings_from_db(ctx.db)
        lm_ready = None
        if settings["use_ai"]:
            try:
                target = current_lm_target(ctx)
            except UserFacingError as exc:
                ctx.log("warning", exc.message)
            else:
                lm_ready = {
                    "model": target["model"],
                    "base_url": target["base_url"],
                    "api_key": ctx.db.setting_get("lm_studio_api_key") or "",
                }
        ffmpeg = _ffmpeg_path()
        if ffmpeg is None:
            ctx.log("warning", "FFmpeg를 찾지 못해 화면 변화는 계산하지 않습니다.")
        return run_fused_segmentation(
            ctx.db,
            workspace=ctx.workspace,
            project_id=ctx.project_id,
            replay_id=prepared["replay_id"],
            settings=settings,
            ffmpeg=ffmpeg,
            lm_ready=lm_ready,
            cancel=ctx.cancelled,
            progress=lambda current, total, detail: ctx.report(current, total, detail),
            log=ctx.log,
        )


class SegmentFusedJob:
    job_type = "segment_fused"
    label = "사건 구간 나누기"
    summary = (
        "게임 기록의 경계 후보와 뽑힌 프레임의 화면 변화를 합쳐 구간을 나눕니다. "
        "애매한 경계만 LM Studio에 확인합니다. 잠긴 구간은 바꾸지 않습니다."
    )

    def steps(self, payload: dict) -> list:
        del payload
        return [_Prepare(), _Fuse()]


def _ffmpeg_path() -> str | None:
    try:
        return resolve_ffmpeg(repo_root()).ffmpeg
    except UserFacingError:
        return None


def _previous(ctx, step_name: str) -> dict:
    for item in ctx.db.checkpoints(ctx.job_id):
        if item["step_name"] == step_name:
            return item["state"]
    raise UserFacingError(f"앞 단계({step_name})의 기록이 없습니다. 이어서 실행해 보세요.")
