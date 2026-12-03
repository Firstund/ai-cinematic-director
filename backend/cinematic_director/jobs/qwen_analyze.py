"""Send timestamped frames and a game summary to LM Studio.

The job does not open the original .mcpr. It reads the project extraction,
the copied frames, and the saved time mapping. MP4 bytes are not sent.
"""

from __future__ import annotations

from cinematic_director.config import DEFAULT_LM_MODEL
from cinematic_director.errors import UserFacingError
from cinematic_director.lm_client import DEFAULT_TIMEOUT_S, check_model, context_budget
from cinematic_director.scene_analyze import analyze_sections


class _Resolve:
    name = "resolve"
    label = "분석 준비"

    def run(self, ctx) -> dict:
        replay_id = ctx.payload.get("replay_id")
        if not isinstance(replay_id, str) or not replay_id:
            raise UserFacingError("어떤 리플레이를 분석할지 정해야 합니다.")
        # The checkpoint must not freeze the model. The analyze step reads settings again.
        target = current_lm_target(ctx)
        _log_target(ctx, target)
        return {
            "replay_id": replay_id,
            "video_id": ctx.payload.get("video_id"),
            "section_ids": ctx.payload.get("section_ids"),
        }


class _Analyze:
    name = "analyze"
    label = "구간 분석"

    def run(self, ctx) -> dict:
        prepared = _previous(ctx, "resolve")
        section_ids = prepared.get("section_ids")
        if section_ids in (None, "all", ""):
            ids = None
        elif isinstance(section_ids, list):
            ids = [str(item) for item in section_ids]
        elif isinstance(section_ids, str):
            ids = [part.strip() for part in section_ids.split(",") if part.strip()]
        else:
            raise UserFacingError("section_ids 형식이 잘못되었습니다.")
        target = current_lm_target(ctx)
        _log_target(ctx, target)
        return analyze_sections(
            ctx.db,
            workspace=ctx.workspace,
            project_id=ctx.project_id,
            replay_id=prepared["replay_id"],
            video_id=prepared.get("video_id"),
            section_ids=ids,
            model=target["model"],
            base_url=target["base_url"],
            api_key=ctx.db.setting_get("lm_studio_api_key") or "",
            timeout_s=DEFAULT_TIMEOUT_S,
            context_tokens=target["context_tokens"],
            cancel=ctx.cancelled,
            progress=lambda current, total, detail: ctx.report(current, total, detail),
            log=ctx.log,
        )


class QwenAnalyzeJob:
    job_type = "qwen_analyze_frames"
    label = "AI 장면 분석"
    summary = (
        "뽑힌 JPEG 프레임과 그 시각의 게임 사건 요약을 LM Studio에 보냅니다. "
        "MP4는 보내지 않습니다. 한 번에 요청 하나만 보내고, 잘못된 JSON은 한 번 더 받은 뒤 실패로 남깁니다."
    )

    def steps(self, payload: dict) -> list:
        del payload
        return [_Resolve(), _Analyze()]


def current_lm_target(ctx) -> dict:
    """Read the saved model id now. A checkpoint or job payload must not override it."""
    stored = ctx.db.setting_get("lm_studio_model")
    model = stored.strip() if isinstance(stored, str) and stored.strip() else DEFAULT_LM_MODEL
    base_url = ctx.db.setting_get("lm_studio_base_url") or ""
    api_key = ctx.db.setting_get("lm_studio_api_key") or ""
    report = check_model(base_url, api_key, model, timeout=8)
    if not report.get("reachable"):
        raise UserFacingError("LM Studio 서버에 연결하지 못했습니다. Developer 서버를 켠 뒤 다시 실행하세요.")
    if report.get("auth_ok") is False:
        raise UserFacingError("LM Studio가 인증을 거절했습니다. 토큰을 확인하세요.")
    if not report.get("resolved_model"):
        listed = ", ".join(item["id"] for item in report.get("model_choices") or []) or "없음"
        raise UserFacingError(
            f"모델 '{model}' 를 서버 목록에서 고르지 못했습니다. 쓸 수 있는 모델: {listed}. "
            "화면의 '이 모델 쓰기'로 저장한 뒤 이어서 실행하세요."
        )
    resolved = report["resolved_model"]
    if not report.get("model_loaded"):
        raise UserFacingError(f"모델 '{resolved}' 가 로드되어 있지 않습니다. LM Studio에서 로드한 뒤 다시 실행하세요.")
    if report.get("model_vision") is False:
        raise UserFacingError(f"모델 '{resolved}' 는 비전 모델이 아닙니다. Qwen3-VL 처럼 이미지를 받는 모델을 고르세요.")
    return {
        "model": resolved,
        "configured_model": model,
        "base_url": report["base_url"],
        "context_tokens": context_budget(report),
        "context_exposed": bool(report.get("model_context_exposed")),
        "notes": list(report.get("notes") or []),
    }


def _log_target(ctx, target: dict) -> None:
    for note in target["notes"]:
        if "골랐습니다" in note or "그것을 씁니다" in note:
            ctx.log("info", note)
    ctx.log("info", f"모델 {target['model']}, 컨텍스트 {target['context_tokens']} 토큰으로 준비합니다. 영상 파일은 보내지 않습니다.")
    if not target["context_exposed"]:
        ctx.log("info", "서버가 로드된 컨텍스트 길이를 알려주지 않아 Phase 0의 8192를 기준으로 프레임 수를 잡습니다.")


def _previous(ctx, step_name: str) -> dict:
    for item in ctx.db.checkpoints(ctx.job_id):
        if item["step_name"] == step_name:
            return item["state"]
    raise UserFacingError(f"앞 단계({step_name})의 기록이 없습니다. 이어서 실행해 보세요.")
