"""JSON routes. Progress is pushed with Server-Sent Events, not polling."""

from __future__ import annotations

import json
import queue
import shutil
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from cinematic_director import __version__
from cinematic_director.db import new_id
from cinematic_director.errors import UserFacingError
from cinematic_director.fsbrowse import list_directory
from cinematic_director.jobs.registry import JOBS, get_job as lookup_job, list_capabilities
from cinematic_director.jobs.runner import TERMINAL
from cinematic_director.lmstudio import api_key_mode, normalize_base_url
from cinematic_director.lm_client import check_model, ping_model
from cinematic_director.config import DEFAULT_LM_MODEL
from cinematic_director.segment_events import apply_rule_segments
from cinematic_director.section_reset import list_resets, reset_sections, restore_sections
from cinematic_director.scene_analyze import frame_set_dir_mapping, present_analysis
from cinematic_director.boundary import accept_proposal, reject_proposal
from cinematic_director.replay_files import normalize_entered_path
from cinematic_director.api.media import register_media_routes, resolve_mp4
from cinematic_director.jobs.frame_sample import sampling_settings
from cinematic_director.timeline import (
    add_section,
    delete_section,
    split_section,
    timeline_document,
    update_section,
)


class ProjectBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class SettingsBody(BaseModel):
    lm_studio_base_url: str
    lm_studio_api_key: str | None = None
    lm_studio_model: str | None = None
    segment_event_weight: float | None = None
    segment_visual_weight: float | None = None
    segment_min_ms: int | None = None
    segment_tolerance_ms: int | None = None
    segment_use_ai: bool | None = None


class ReplayBody(BaseModel):
    source_path: str


class JobBody(BaseModel):
    type: str
    payload: dict[str, Any] = Field(default_factory=dict)


class SectionBody(BaseModel):
    replay_id: str
    start_ms: int
    end_ms: int
    label: str | None = None
    lead_player_uuid: str | None = None


class SectionPatch(BaseModel):
    start_ms: int | None = None
    end_ms: int | None = None
    label: str | None = None
    lead_player_uuid: str | None = None
    clear_lead: bool = False
    unlock: bool = False


class SplitBody(BaseModel):
    at_ms: int | None = None


class SegmentBody(BaseModel):
    replay_id: str


class RestoreBody(BaseModel):
    replay_id: str
    version: int | None = None


class AnalyzeBody(BaseModel):
    replay_id: str
    video_id: str | None = None
    section_ids: list[str] | str | None = None


def register_routes(app: FastAPI) -> None:
    register_media_routes(app)

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__, "phase": 3}

    @app.get("/api/capabilities")
    def capabilities():
        return {
            "phase": 3,
            "version": __version__,
            "jobs": list_capabilities(),
            "rules": [
                "원본 .mcpr 과 원본 MP4 는 읽기만 하고, 프로젝트 폴더의 복사본만 사용합니다.",
                "추출 JSON과 프레임 목록은 이 프로그램의 형식입니다. ReplayMod 형식이 아닙니다.",
                "t=0 패킷은 초기 상태이며 재생 중 사건으로 세지 않습니다.",
                "영상 시작이 리플레이 0초라는 보장은 없습니다. 기본 시간 맞추기는 시작 차이 0, 배속 1입니다.",
                "LM Studio에 MP4를 직접 보내지 않습니다. Phase 0에서 그 경로는 거절되었습니다.",
                "AI 분석은 프레임 이미지와 게임 기록 요약만 보내고, 사용자가 잠근 구간은 덮어쓰지 않습니다.",
                "긴 작업은 이 컴퓨터의 백그라운드 작업으로 돌고, 진행은 SSE로 전달합니다.",
            ],
        }

    @app.get("/api/settings")
    def get_settings(request: Request):
        db = request.app.state.db
        base_url = db.setting_get("lm_studio_base_url")
        stored_key = db.setting_get("lm_studio_api_key") or ""
        model = db.setting_get("lm_studio_model") or DEFAULT_LM_MODEL
        return {
            "lm_studio_base_url": base_url,
            "api_key_mode": api_key_mode(stored_key),
            "lm_studio_model": model,
            **_segment_settings(db),
        }

    @app.put("/api/settings")
    def put_settings(body: SettingsBody, request: Request):
        db = request.app.state.db
        url = normalize_base_url(body.lm_studio_base_url)
        db.setting_set("lm_studio_base_url", url)
        if body.lm_studio_api_key is not None:
            db.setting_set("lm_studio_api_key", body.lm_studio_api_key.strip())
        if body.lm_studio_model is not None:
            db.setting_set("lm_studio_model", _clean_model(body.lm_studio_model))
        _save_segment_settings(db, body)
        stored_key = db.setting_get("lm_studio_api_key") or ""
        model = db.setting_get("lm_studio_model") or DEFAULT_LM_MODEL
        return {
            "lm_studio_base_url": url,
            "api_key_mode": api_key_mode(stored_key),
            "lm_studio_model": model,
            **_segment_settings(db),
        }

    @app.get("/api/lmstudio/status")
    def lmstudio_status(request: Request):
        db = request.app.state.db
        base_url = db.setting_get("lm_studio_base_url") or ""
        api_key = db.setting_get("lm_studio_api_key") or ""
        model = db.setting_get("lm_studio_model") or DEFAULT_LM_MODEL
        report = check_model(base_url, api_key, model)
        blob = json.dumps(report, ensure_ascii=False)
        secret = api_key.strip()
        if secret and secret in blob:
            raise UserFacingError("상태 응답에 토큰이 포함되어 전송을 멈췄습니다.", status_code=500, code="internal")
        return report

    @app.post("/api/lmstudio/test")
    def lmstudio_test(request: Request):
        db = request.app.state.db
        base_url = db.setting_get("lm_studio_base_url") or ""
        api_key = db.setting_get("lm_studio_api_key") or ""
        model = db.setting_get("lm_studio_model") or DEFAULT_LM_MODEL
        result = ping_model(base_url, api_key, model)
        blob = json.dumps(result, ensure_ascii=False)
        secret = api_key.strip()
        if secret and secret in blob:
            raise UserFacingError("시험 응답에 토큰이 포함되어 전송을 멈췄습니다.", status_code=500, code="internal")
        return result

    @app.get("/api/fs/list")
    def fs_list(request: Request, path: str | None = None, kind: str = "mcpr"):
        del request
        return list_directory(path, file_kind=kind)

    @app.get("/api/projects")
    def list_projects(request: Request):
        return request.app.state.db.project_list()

    @app.post("/api/projects", status_code=201)
    def create_project(body: ProjectBody, request: Request):
        name = _clean_name(body.name)
        project_id = new_id()
        settings = request.app.state.settings
        workspace = (settings.data_dir / "projects" / project_id).resolve()
        _assert_inside(workspace, settings.data_dir)
        (workspace / "replays").mkdir(parents=True, exist_ok=True)
        return request.app.state.db.project_insert(project_id, name, str(workspace))

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str, request: Request):
        project = request.app.state.db.project_get(project_id)
        if project is None:
            raise UserFacingError("프로젝트를 찾지 못했습니다.", status_code=404, code="not_found")
        return project

    @app.patch("/api/projects/{project_id}")
    def rename_project(project_id: str, body: ProjectBody, request: Request):
        db = request.app.state.db
        if db.project_get(project_id) is None:
            raise UserFacingError("프로젝트를 찾지 못했습니다.", status_code=404, code="not_found")
        db.project_rename(project_id, _clean_name(body.name))
        return db.project_get(project_id)

    @app.delete("/api/projects/{project_id}")
    def delete_project(project_id: str, request: Request):
        db = request.app.state.db
        project = db.project_get(project_id)
        if project is None:
            raise UserFacingError("프로젝트를 찾지 못했습니다.", status_code=404, code="not_found")
        active = [job for job in db.job_list(project_id) if job["status"] in {"queued", "running", "cancel_requested"}]
        if active:
            raise UserFacingError("진행 중인 작업이 있습니다. 작업이 끝난 뒤에 프로젝트를 삭제하세요.")
        workspace = Path(project["workspace_dir"])
        _assert_inside(workspace, request.app.state.settings.data_dir)
        if workspace.exists():
            shutil.rmtree(workspace)
        db.project_delete(project_id)
        return {"ok": True, "id": project_id}

    @app.get("/api/projects/{project_id}/replays")
    def list_replays(project_id: str, request: Request):
        _require_project(request, project_id)
        return request.app.state.db.replay_list(project_id)

    @app.post("/api/projects/{project_id}/replays", status_code=202)
    def import_replay(project_id: str, body: ReplayBody, request: Request):
        _require_project(request, project_id)
        _resolve_mcpr(body.source_path)
        return _enqueue(
            request,
            project_id,
            "replay_import",
            {"source_path": body.source_path, "replay_id": new_id()},
        )

    @app.get("/api/projects/{project_id}/players")
    def list_players(project_id: str, request: Request, replay_id: str | None = None):
        _require_project(request, project_id)
        replay = _require_replay(request, project_id, replay_id)
        document = timeline_document(request.app.state.db, project_id, replay["id"])
        return {
            "replayId": replay["id"],
            "players": document["players"],
            "recorder": document["recorder"],
            "timeModel": document["timeModel"],
            "spanGapNote": document["spanGapNote"],
            "meta": document["meta"],
        }

    @app.get("/api/projects/{project_id}/timeline")
    def get_timeline(project_id: str, request: Request, replay_id: str | None = None):
        _require_project(request, project_id)
        replay = _require_replay(request, project_id, replay_id)
        return timeline_document(request.app.state.db, project_id, replay["id"])

    @app.post("/api/projects/{project_id}/timeline/sections", status_code=201)
    def create_section(project_id: str, body: SectionBody, request: Request):
        _require_project(request, project_id)
        _require_replay(request, project_id, body.replay_id)
        return add_section(
            request.app.state.db,
            project_id,
            body.replay_id,
            body.start_ms,
            body.end_ms,
            body.label,
            body.lead_player_uuid,
        )

    @app.patch("/api/timeline/sections/{section_id}")
    def patch_section(section_id: str, body: SectionPatch, request: Request):
        return update_section(
            request.app.state.db,
            section_id,
            start_ms=body.start_ms,
            end_ms=body.end_ms,
            label=body.label,
            lead_uuid=body.lead_player_uuid,
            clear_lead=body.clear_lead,
            unlock=body.unlock,
        )

    @app.delete("/api/timeline/sections/{section_id}")
    def remove_section(section_id: str, request: Request):
        return delete_section(request.app.state.db, section_id)

    @app.post("/api/timeline/sections/{section_id}/split")
    def split_timeline_section(section_id: str, body: SplitBody, request: Request):
        return split_section(request.app.state.db, section_id, body.at_ms)

    @app.post("/api/projects/{project_id}/timeline/segment")
    def segment_timeline(project_id: str, body: SegmentBody, request: Request):
        _require_project(request, project_id)
        _require_replay(request, project_id, body.replay_id)
        return apply_rule_segments(request.app.state.db, project_id, body.replay_id)

    @app.post("/api/projects/{project_id}/timeline/segment-job", status_code=202)
    def segment_job(project_id: str, body: SegmentBody, request: Request):
        _require_project(request, project_id)
        _require_replay(request, project_id, body.replay_id)
        return _enqueue(request, project_id, "segment_fused", {"replay_id": body.replay_id})

    @app.post("/api/projects/{project_id}/events/refine-job", status_code=202)
    def refine_events_job(project_id: str, body: SegmentBody, request: Request):
        _require_project(request, project_id)
        _require_replay(request, project_id, body.replay_id)
        return _enqueue(request, project_id, "event_refine", {"replay_id": body.replay_id})

    @app.get("/api/projects/{project_id}/events/refinement")
    def get_refinement(project_id: str, request: Request, replay_id: str):
        project = _require_project(request, project_id)
        replay = _require_replay(request, project_id, replay_id)
        return _refinement_view(request, project, replay)

    @app.post("/api/projects/{project_id}/events/refinement/revert")
    def revert_events(project_id: str, body: SegmentBody, request: Request):
        project = _require_project(request, project_id)
        replay = _require_replay(request, project_id, body.replay_id)
        from cinematic_director.event_refine import revert_refinement

        revert_refinement(Path(project["workspace_dir"]), replay["id"])
        return _refinement_view(request, project, replay)

    @app.get("/api/projects/{project_id}/timeline/resets")
    def timeline_resets(project_id: str, request: Request, replay_id: str):
        _require_project(request, project_id)
        _require_replay(request, project_id, replay_id)
        return list_resets(request.app.state.db, project_id, replay_id)

    @app.post("/api/projects/{project_id}/timeline/reset")
    def timeline_reset(project_id: str, body: SegmentBody, request: Request):
        _require_project(request, project_id)
        _require_replay(request, project_id, body.replay_id)
        return reset_sections(request.app.state.db, project_id, body.replay_id)

    @app.post("/api/projects/{project_id}/timeline/restore")
    def timeline_restore(project_id: str, body: RestoreBody, request: Request):
        _require_project(request, project_id)
        _require_replay(request, project_id, body.replay_id)
        return restore_sections(request.app.state.db, project_id, body.replay_id, body.version)

    @app.post("/api/projects/{project_id}/analyze", status_code=202)
    def analyze_project(project_id: str, body: AnalyzeBody, request: Request):
        _require_project(request, project_id)
        _require_replay(request, project_id, body.replay_id)
        payload: dict[str, Any] = {"replay_id": body.replay_id}
        if body.video_id:
            payload["video_id"] = body.video_id
        if body.section_ids not in (None, "all"):
            payload["section_ids"] = body.section_ids
        return _enqueue(request, project_id, "qwen_analyze_frames", payload)

    @app.get("/api/projects/{project_id}/analyses")
    def list_analyses(project_id: str, request: Request, replay_id: str, section_id: str | None = None):
        _require_project(request, project_id)
        _require_replay(request, project_id, replay_id)
        db = request.app.state.db
        mapping = frame_set_dir_mapping(db, project_id, replay_id)
        rows = db.scene_analysis_list(project_id, replay_id)
        if section_id:
            rows = [row for row in rows if row["section_id"] == section_id]
        latest: dict[str, dict[str, Any]] = {}
        for row in rows:
            latest[row["section_id"]] = row
        return {
            "analyses": [present_analysis(db, row, mapping) for row in latest.values()],
            "proposals": [_public_proposal(item) for item in db.proposal_list(project_id, replay_id)],
        }

    @app.post("/api/boundary-proposals/{proposal_id}/accept")
    def accept_boundary(proposal_id: str, request: Request):
        return accept_proposal(request.app.state.db, proposal_id)

    @app.post("/api/boundary-proposals/{proposal_id}/reject")
    def reject_boundary(proposal_id: str, request: Request):
        return _public_proposal(reject_proposal(request.app.state.db, proposal_id))

    @app.get("/api/projects/{project_id}/jobs")
    def list_jobs(project_id: str, request: Request):
        _require_project(request, project_id)
        return [_present_job(request, job["id"], with_logs=False) for job in request.app.state.db.job_list(project_id)]

    @app.post("/api/projects/{project_id}/jobs", status_code=202)
    def create_job(project_id: str, body: JobBody, request: Request):
        _require_project(request, project_id)
        payload = dict(body.payload)
        if body.type == "replay_import":
            source = payload.get("source_path")
            if not isinstance(source, str):
                raise UserFacingError("source_path 가 필요합니다.")
            _resolve_mcpr(source)
            payload.setdefault("replay_id", new_id())
        elif body.type == "video_import":
            source = payload.get("source_path")
            if not isinstance(source, str):
                raise UserFacingError("source_path 가 필요합니다.")
            resolve_mp4(source)
            payload.setdefault("video_id", new_id())
        elif body.type == "ffmpeg_extract_frames":
            sampling_settings(payload)
        elif body.type == "qwen_analyze_frames":
            if not isinstance(payload.get("replay_id"), str) or not payload.get("replay_id"):
                raise UserFacingError("replay_id 가 필요합니다.")
        elif body.type not in JOBS:
            lookup_job(body.type)
        return _enqueue(request, project_id, body.type, payload)

    @app.get("/api/jobs/{job_id}")
    def read_job(job_id: str, request: Request):
        return _present_job(request, job_id, with_logs=True)

    @app.get("/api/jobs/{job_id}/logs")
    def get_logs(job_id: str, request: Request):
        if request.app.state.db.job_get(job_id) is None:
            raise UserFacingError("작업을 찾지 못했습니다.", status_code=404, code="not_found")
        return request.app.state.db.logs(job_id)

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str, request: Request):
        db = request.app.state.db
        if db.job_get(job_id) is None:
            raise UserFacingError("작업을 찾지 못했습니다.", status_code=404, code="not_found")
        status = db.job_request_cancel(job_id)
        if status is None:
            raise UserFacingError("이미 끝난 작업은 취소할 수 없습니다.", code="not_cancellable")
        return _present_job(request, job_id, with_logs=False)

    @app.post("/api/jobs/{job_id}/resume")
    def resume_job(job_id: str, request: Request):
        return _requeue(request, job_id, clear_checkpoints=False)

    @app.post("/api/jobs/{job_id}/retry")
    def retry_job(job_id: str, request: Request):
        return _requeue(request, job_id, clear_checkpoints=True)

    @app.get("/api/jobs/{job_id}/events")
    def job_events(job_id: str, request: Request):
        db = request.app.state.db
        if db.job_get(job_id) is None:
            raise UserFacingError("작업을 찾지 못했습니다.", status_code=404, code="not_found")
        hub = request.app.state.hub

        def generate():
            box = hub.subscribe(job_id)
            try:
                snapshot = _present_job(request, job_id, with_logs=True)
                yield _sse("snapshot", snapshot)
                if snapshot["status"] in TERMINAL:
                    yield _sse("done", {"status": snapshot["status"], "error": snapshot["error"], "result": snapshot["result"]})
                    return
                while True:
                    try:
                        event_type, data = box.get(timeout=15)
                    except queue.Empty:
                        yield ": heartbeat\n\n"
                        current = db.job_get(job_id)
                        if current and current["status"] in TERMINAL:
                            fresh = _present_job(request, job_id, with_logs=True)
                            yield _sse("snapshot", fresh)
                            yield _sse("done", {"status": fresh["status"], "error": fresh["error"], "result": fresh["result"]})
                            return
                        continue
                    yield _sse(event_type, data)
                    if event_type == "done":
                        return
            finally:
                hub.unsubscribe(job_id, box)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )


def _enqueue(request: Request, project_id: str, job_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    definition = lookup_job(job_type)
    steps = [{"name": step.name, "label": step.label} for step in definition.steps(payload)]
    job = request.app.state.db.job_insert(new_id(), project_id, job_type, payload, steps)
    request.app.state.runner.start(job["id"])
    return _present_job(request, job["id"], with_logs=False)


def _requeue(request: Request, job_id: str, *, clear_checkpoints: bool) -> dict[str, Any]:
    db = request.app.state.db
    if db.job_get(job_id) is None:
        raise UserFacingError("작업을 찾지 못했습니다.", status_code=404, code="not_found")
    if not db.job_requeue(job_id, clear_checkpoints=clear_checkpoints):
        raise UserFacingError(
            "끝나지 않은 작업은 이어서 실행할 수 없습니다. 끝난 뒤, 실패한 뒤, 또는 멈춘 뒤에 다시 하세요.",
            code="not_resumable",
        )
    request.app.state.runner.start(job_id)
    return _present_job(request, job_id, with_logs=False)


def _present_job(request: Request, job_id: str, *, with_logs: bool) -> dict[str, Any]:
    db = request.app.state.db
    job = db.job_get(job_id)
    if job is None:
        raise UserFacingError("작업을 찾지 못했습니다.", status_code=404, code="not_found")
    checkpoints = [
        {"step_index": item["step_index"], "step_name": item["step_name"], "created_at": item["created_at"]}
        for item in db.checkpoints(job_id)
    ]
    body = {**job, "checkpoints": checkpoints}
    if with_logs:
        body["logs"] = db.logs(job_id)
    else:
        body["logs"] = []
    return body


def _require_replay(request: Request, project_id: str, replay_id: str | None) -> dict[str, Any]:
    replays = request.app.state.db.replay_list(project_id)
    if replay_id:
        found = next((item for item in replays if item["id"] == replay_id), None)
        if found is None:
            raise UserFacingError("리플레이를 찾지 못했습니다.", status_code=404, code="not_found")
        return found
    if len(replays) == 1:
        return replays[0]
    if not replays:
        raise UserFacingError("가져온 리플레이가 없습니다.", status_code=404, code="not_found")
    raise UserFacingError("리플레이가 여러 개입니다. replay_id 가 필요합니다.")


def _require_project(request: Request, project_id: str) -> dict[str, Any]:
    project = request.app.state.db.project_get(project_id)
    if project is None:
        raise UserFacingError("프로젝트를 찾지 못했습니다.", status_code=404, code="not_found")
    return project


def _refinement_view(request: Request, project: dict[str, Any], replay: dict[str, Any]) -> dict[str, Any]:
    from cinematic_director.event_refine import list_versions, load_current, public_event

    extraction = request.app.state.db.extraction_latest(project["id"], replay["id"])
    sha = None if extraction is None else (extraction.get("summary") or {}).get("inputSha256")
    workspace = Path(project["workspace_dir"])
    current = load_current(workspace, replay["id"], sha)
    raw = load_current(workspace, replay["id"], None)
    stale = raw is not None and current is None and sha is not None and raw.get("extractionSha") not in {None, sha}
    events = [public_event(item) for item in (current or {}).get("events") or []]
    return {
        "active": current is not None,
        "stale": stale,
        "version": None if current is None else current.get("version"),
        "versions": list_versions(workspace, replay["id"]),
        "notice": None if current is None else current.get("notice"),
        "model": None if current is None else current.get("model"),
        "droppedNoise": 0 if current is None else current.get("droppedNoise") or 0,
        "events": events,
    }


def _segment_settings(db) -> dict[str, Any]:
    from cinematic_director.segment_fuse import segment_settings_from_db

    settings = segment_settings_from_db(db)
    return {
        "segment_event_weight": settings["event_weight"],
        "segment_visual_weight": settings["visual_weight"],
        "segment_min_ms": settings["min_ms"],
        "segment_tolerance_ms": settings["tolerance_ms"],
        "segment_use_ai": settings["use_ai"],
    }


def _save_segment_settings(db, body: SettingsBody) -> None:
    if body.segment_event_weight is not None:
        db.setting_set("segment_event_weight", str(_bounded(body.segment_event_weight, 0, 5)))
    if body.segment_visual_weight is not None:
        db.setting_set("segment_visual_weight", str(_bounded(body.segment_visual_weight, 0, 5)))
    if body.segment_min_ms is not None:
        db.setting_set("segment_min_ms", str(int(_bounded(body.segment_min_ms, 1000, 60000))))
    if body.segment_tolerance_ms is not None:
        db.setting_set("segment_tolerance_ms", str(int(_bounded(body.segment_tolerance_ms, 200, 10000))))
    if body.segment_use_ai is not None:
        db.setting_set("segment_use_ai", "1" if body.segment_use_ai else "0")


def _bounded(value: float, low: float, high: float) -> float:
    return min(high, max(low, float(value)))


def _clean_model(value: str) -> str:
    text = value.strip()
    if not text or any(char.isspace() for char in text) or len(text) > 200:
        raise UserFacingError("모델 이름을 확인해 주세요. 공백 없이 LM Studio에 보이는 id를 넣습니다.")
    return text


def _public_proposal(proposal: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": proposal["id"],
        "projectId": proposal["project_id"],
        "replayId": proposal["replay_id"],
        "sectionId": proposal["section_id"],
        "analysisId": proposal["analysis_id"],
        "action": proposal["action"],
        "payload": proposal["payload"],
        "validation": proposal["validation"],
        "status": proposal["status"],
        "createdAt": proposal["created_at"],
        "decidedAt": proposal["decided_at"],
    }


def _clean_name(name: str) -> str:
    text = name.strip()
    if not text:
        raise UserFacingError("프로젝트 이름을 입력해 주세요.")
    if len(text) > 200:
        raise UserFacingError("프로젝트 이름은 200자 이하로 해 주세요.")
    return text


def _resolve_mcpr(raw: str) -> Path:
    entered = normalize_entered_path(raw)
    if not entered:
        raise UserFacingError("리플레이 파일 경로를 입력해 주세요.")
    path = Path(entered)
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    else:
        path = path.resolve()
    if path.suffix.lower() != ".mcpr":
        raise UserFacingError("Replay Mod 파일(.mcpr)만 가져옵니다.")
    if not path.is_file():
        raise UserFacingError(f"파일을 찾지 못했습니다: {path}")
    return path


def _assert_inside(path: Path, root: Path) -> None:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise UserFacingError("프로젝트 폴더가 데이터 폴더 밖을 가리킵니다.", code="unsafe_path") from exc


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
