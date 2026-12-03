"""Refine raw events with analysis frames. Settings and the model are read now."""

from __future__ import annotations

from pathlib import Path

from cinematic_director.config import repo_root
from cinematic_director.errors import UserFacingError
from cinematic_director.event_refine import run_event_refinement
from cinematic_director.ffmpeg_runtime import resolve_ffmpeg
from cinematic_director.jobs.qwen_analyze import current_lm_target
from cinematic_director.segment_fuse import _load_frames, segment_settings_from_db


class _Prepare:
    name = "prepare"
    label = "사건 다듬기 준비"

    def run(self, ctx) -> dict:
        replay_id = ctx.payload.get("replay_id")
        if not isinstance(replay_id, str) or not replay_id:
            raise UserFacingError("어떤 리플레이의 사건을 다듬을지 정해야 합니다.")
        extraction = ctx.db.extraction_latest(ctx.project_id, replay_id)
        if extraction is None:
            raise UserFacingError("아직 추출 결과가 없습니다. 먼저 플레이어와 사건을 추출하세요.", code="no_extraction")
        if not _load_frames(ctx.db, ctx.project_id, replay_id):
            raise UserFacingError("분석 프레임이 없습니다. 영상을 넣고 프레임을 뽑은 뒤 다시 누르세요.", code="no_frames")
        ctx.log("info", "원본 기록은 그대로 두고, 다듬은 사건을 새 버전으로 저장합니다.")
        return {"replay_id": replay_id}


class _Refine:
    name = "refine"
    label = "영상과 기록 맞추기"

    def run(self, ctx) -> dict:
        prepared = _previous(ctx, "prepare")
        replay_id = prepared["replay_id"]
        extraction = ctx.db.extraction_latest(ctx.project_id, replay_id)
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
        ffmpeg = None
        try:
            ffmpeg = resolve_ffmpeg(repo_root()).ffmpeg
        except UserFacingError as exc:
            ctx.log("warning", exc.message)
        return run_event_refinement(
            workspace=ctx.workspace,
            extraction_dir=Path(extraction["output_dir"]),
            extraction_sha=(extraction.get("summary") or {}).get("inputSha256"),
            replay_id=replay_id,
            frames=_load_frames(ctx.db, ctx.project_id, replay_id),
            ffmpeg=ffmpeg,
            tolerance_ms=int(settings["tolerance_ms"]),
            use_ai=bool(settings["use_ai"]),
            lm_ready=lm_ready,
            cancel=ctx.cancelled,
            progress=lambda current, total, detail: ctx.report(current, total, detail),
            log=ctx.log,
        )


class EventRefineJob:
    job_type = "event_refine"
    label = "영상과 함께 사건 다시 추출"
    summary = (
        "이미 추출한 게임 기록은 그대로 두고, 분석 프레임의 색·밝기·움직임과 맞춰 사건 시각과 종류를 다듬습니다. "
        "애매한 사건만 LM Studio에 확인합니다."
    )

    def steps(self, payload: dict) -> list:
        del payload
        return [_Prepare(), _Refine()]


def _previous(ctx, step_name: str) -> dict:
    for item in ctx.db.checkpoints(ctx.job_id):
        if item["step_name"] == step_name:
            return item["state"]
    raise UserFacingError(f"앞 단계({step_name})의 기록이 없습니다. 이어서 실행해 보세요.")
