"""Analysis video, frame manifest, and the synced lookup."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from cinematic_director.analysis_camera import normalize_options

from cinematic_director.db import new_id
from cinematic_director.errors import UserFacingError
from cinematic_director.frame_manifest import apply_mapping, read_manifest, write_manifest
from cinematic_director.jobs.frame_sample import sampling_settings
from cinematic_director.replay_files import normalize_entered_path
from cinematic_director.sync_view import frames_dir, load_manifest_for_video, lookup, mapping_path
from cinematic_director.time_mapping import mapping_from_request, write_mapping_file

_FRAME_NAME = re.compile(r"f_\d{6}\.jpg$")


class VideoBody(BaseModel):
    source_path: str
    replay_id: str | None = None


class MappingBody(BaseModel):
    offset_ms: float | None = None
    speed: float | None = None
    points: list[dict[str, Any]] = Field(default_factory=list)
    reset: bool = False
    replay_id: str | None = None


class AnalysisBody(BaseModel):
    replay_id: str | None = None
    distance: float | None = None
    height: float | None = None
    interval_ms: int | None = None


class SampleBody(BaseModel):
    video_id: str | None = None
    interval_ms: int | None = None
    fps: float | None = None
    max_width: int | None = None
    max_height: int | None = None
    frames_per_chunk: int | None = None


def register_media_routes(app: FastAPI) -> None:
    @app.get("/api/projects/{project_id}/videos")
    def list_videos(project_id: str, request: Request):
        _require_project(request, project_id)
        return [_present(request, video) for video in request.app.state.db.video_list(project_id)]

    @app.post("/api/projects/{project_id}/videos", status_code=202)
    def import_video(project_id: str, body: VideoBody, request: Request):
        _require_project(request, project_id)
        resolve_mp4(body.source_path)
        if body.replay_id:
            _require_replay_id(request, project_id, body.replay_id)
        payload: dict[str, Any] = {"source_path": body.source_path, "video_id": new_id()}
        if body.replay_id:
            payload["replay_id"] = body.replay_id
        return _enqueue(request, project_id, "video_import", payload)

    @app.get("/api/projects/{project_id}/videos/{video_id}")
    def get_video(project_id: str, video_id: str, request: Request):
        _require_project(request, project_id)
        return _present(request, _require_video(request, project_id, video_id))

    @app.get("/api/projects/{project_id}/videos/{video_id}/media")
    def video_media(project_id: str, video_id: str, request: Request):
        video = _require_video(request, project_id, video_id)
        path = _inside_workspace(request, project_id, Path(video["copy_path"]))
        return FileResponse(path, media_type="video/mp4", filename=video["original_filename"])

    @app.get("/api/projects/{project_id}/videos/{video_id}/frames")
    def frame_manifest(project_id: str, video_id: str, request: Request):
        _require_video(request, project_id, video_id)
        manifest = _manifest(request, project_id, video_id, restamp=True)
        if manifest is None:
            raise UserFacingError("아직 프레임이 없습니다. 프레임 뽑기를 실행해 주세요.", status_code=404, code="no_frames")
        return manifest

    @app.get("/api/projects/{project_id}/videos/{video_id}/frames/{name}")
    def frame_file(project_id: str, video_id: str, name: str, request: Request):
        _require_video(request, project_id, video_id)
        if not _FRAME_NAME.match(name):
            raise UserFacingError("프레임 파일 이름이 아닙니다.", status_code=404, code="not_found")
        project = _require_project(request, project_id)
        path = (frames_dir(Path(project["workspace_dir"]), video_id) / name).resolve()
        _inside_workspace(request, project_id, path)
        if not path.is_file():
            raise UserFacingError("그 프레임이 아직 없습니다.", status_code=404, code="not_found")
        return FileResponse(path, media_type="image/jpeg")

    @app.put("/api/projects/{project_id}/videos/{video_id}/mapping")
    def put_mapping(project_id: str, video_id: str, body: MappingBody, request: Request):
        video = _require_video(request, project_id, video_id)
        replay_id = body.replay_id if body.replay_id is not None else video.get("replay_id")
        if replay_id:
            _require_replay_id(request, project_id, replay_id)
        mapping = mapping_from_request(
            offset_ms=body.offset_ms,
            speed=body.speed,
            points=body.points,
            reset=body.reset,
            replay_id=replay_id,
        )
        db = request.app.state.db
        db.mapping_upsert(video_id, project_id, mapping)
        project = _require_project(request, project_id)
        write_mapping_file(mapping_path(Path(project["workspace_dir"]), video_id), mapping)
        _manifest(request, project_id, video_id, restamp=True)
        return mapping

    @app.post("/api/projects/{project_id}/videos/{video_id}/frames", status_code=202)
    def start_sampling(project_id: str, video_id: str, body: SampleBody, request: Request):
        _require_video(request, project_id, video_id)
        payload = {
            "video_id": video_id,
            "interval_ms": body.interval_ms,
            "fps": body.fps,
            "max_width": body.max_width,
            "max_height": body.max_height,
            "frames_per_chunk": body.frames_per_chunk,
        }
        payload = {key: value for key, value in payload.items() if value is not None}
        payload["video_id"] = video_id
        sampling_settings(payload)
        return _enqueue(request, project_id, "ffmpeg_extract_frames", payload)

    @app.get("/api/projects/{project_id}/analysis-replays")
    def list_analysis(project_id: str, request: Request):
        _require_project(request, project_id)
        return [_present_analysis(project_id, item) for item in request.app.state.db.analysis_list(project_id)]

    @app.post("/api/projects/{project_id}/analysis-replays", status_code=202)
    def create_analysis(project_id: str, body: AnalysisBody, request: Request):
        _require_project(request, project_id)
        normalize_options(body.distance, body.height, body.interval_ms)
        payload: dict[str, Any] = {}
        if body.replay_id:
            _require_replay_id(request, project_id, body.replay_id)
            payload["replay_id"] = body.replay_id
        if body.distance is not None:
            payload["distance"] = body.distance
        if body.height is not None:
            payload["height"] = body.height
        if body.interval_ms is not None:
            payload["interval_ms"] = body.interval_ms
        return _enqueue(request, project_id, "analysis_replay", payload)

    @app.get("/api/projects/{project_id}/analysis-replays/{export_id}/file")
    def download_analysis(project_id: str, export_id: str, request: Request):
        project = _require_project(request, project_id)
        row = request.app.state.db.analysis_get(export_id)
        if row is None or row["project_id"] != project_id:
            raise UserFacingError("분석용 리플레이를 찾지 못했습니다.", status_code=404, code="not_found")
        path = Path(row["path"]).resolve()
        root = Path(project["workspace_dir"]).resolve()
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise UserFacingError("그 파일은 프로젝트 폴더 밖에 있습니다.", code="unsafe_path") from exc
        if not path.is_file():
            raise UserFacingError("분석용 리플레이 파일이 없습니다.", status_code=404, code="not_found")
        return FileResponse(path, media_type="application/octet-stream", filename=path.name)

    @app.get("/api/projects/{project_id}/sync")
    def sync_lookup(
        project_id: str,
        request: Request,
        video_id: str | None = None,
        replay_id: str | None = None,
        video_time_ms: float | None = None,
        replay_time_ms: float | None = None,
        window_ms: int = 1500,
    ):
        project = _require_project(request, project_id)
        video = _pick_video(request, project_id, video_id)
        if window_ms < 0 or window_ms > 60_000:
            raise UserFacingError("주변 사건 범위는 0에서 60초 사이로 해 주세요.")
        mapping = request.app.state.db.mapping_get(video["id"])
        if mapping is None:
            from cinematic_director.time_mapping import default_mapping

            mapping = default_mapping(replay_id=video.get("replay_id"))
        manifest = _manifest(request, project_id, video["id"], restamp=False)
        replay, extraction = _optional_replay(request, project_id, replay_id or video.get("replay_id"))
        sections: list[dict] = []
        players: list[dict] = []
        recorder = None
        duration_ms = None
        extraction_dir = None
        if replay is not None and extraction is not None:
            summary = extraction["summary"]
            sections = request.app.state.db.section_list(project_id, replay["id"])
            players = list(summary.get("players") or [])
            recorder = summary.get("recorder")
            duration_ms = int((summary.get("timeModel") or {}).get("durationMs") or 0)
            extraction_dir = Path(extraction["output_dir"])
        refined = None
        if replay is not None:
            from cinematic_director.event_refine import load_current

            sha = None if extraction is None else (extraction.get("summary") or {}).get("inputSha256")
            current = load_current(Path(project["workspace_dir"]), replay["id"], sha)
            if current is not None:
                refined = list(current.get("events") or [])
        document = lookup(
            video_time_ms_value=video_time_ms,
            replay_time_ms_value=replay_time_ms,
            mapping=mapping,
            probe=video["probe"],
            manifest=manifest,
            extraction_dir=extraction_dir,
            sections=sections,
            players=players,
            recorder=recorder,
            duration_ms=duration_ms,
            window_ms=window_ms,
            refined_events=refined,
        )
        document["eventsRefined"] = refined is not None
        document["videoId"] = video["id"]
        document["replayId"] = None if replay is None else replay["id"]
        document["projectId"] = project_id
        if document["frame"] and document["frame"].get("file"):
            name = document["frame"]["file"]
            document["frame"]["url"] = f"/api/projects/{project_id}/videos/{video['id']}/frames/{name}"
        document["mediaUrl"] = f"/api/projects/{project_id}/videos/{video['id']}/media"
        del project
        return document


def _present_analysis(project_id: str, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "projectId": project_id,
        "replayId": row["replay_id"],
        "filename": Path(row["path"]).name,
        "sizeBytes": row["size_bytes"],
        "sha256": row["sha256"],
        "sourceSha256": row["source_sha256"],
        "options": row["options"],
        "summary": row["summary"],
        "createdAt": row["created_at"],
        "downloadUrl": f"/api/projects/{project_id}/analysis-replays/{row['id']}/file",
    }


def resolve_mp4(raw: str) -> Path:
    entered = normalize_entered_path(raw)
    if not entered:
        raise UserFacingError("영상 파일 경로를 입력해 주세요.")
    path = Path(entered)
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    else:
        path = path.resolve()
    if path.suffix.lower() != ".mp4":
        raise UserFacingError("분석 영상은 MP4 파일만 가져옵니다.")
    if not path.is_file():
        raise UserFacingError(f"파일을 찾지 못했습니다: {path}")
    return path


def _enqueue(request: Request, project_id: str, job_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    from cinematic_director.api.routes import _enqueue as enqueue_job

    return enqueue_job(request, project_id, job_type, payload)


def _require_project(request: Request, project_id: str) -> dict[str, Any]:
    project = request.app.state.db.project_get(project_id)
    if project is None:
        raise UserFacingError("프로젝트를 찾지 못했습니다.", status_code=404, code="not_found")
    return project


def _require_video(request: Request, project_id: str, video_id: str) -> dict[str, Any]:
    video = request.app.state.db.video_get(video_id)
    if video is None or video["project_id"] != project_id:
        raise UserFacingError("영상을 찾지 못했습니다.", status_code=404, code="not_found")
    return video


def _pick_video(request: Request, project_id: str, video_id: str | None) -> dict[str, Any]:
    if video_id:
        return _require_video(request, project_id, video_id)
    videos = request.app.state.db.video_list(project_id)
    if len(videos) == 1:
        return videos[0]
    if not videos:
        raise UserFacingError("가져온 분석 영상이 없습니다.", status_code=404, code="not_found")
    raise UserFacingError("영상이 여러 개입니다. video_id 가 필요합니다.")


def _require_replay_id(request: Request, project_id: str, replay_id: str) -> dict[str, Any]:
    found = next((item for item in request.app.state.db.replay_list(project_id) if item["id"] == replay_id), None)
    if found is None:
        raise UserFacingError("리플레이를 찾지 못했습니다.", status_code=404, code="not_found")
    return found


def _optional_replay(request: Request, project_id: str, replay_id: str | None):
    replays = request.app.state.db.replay_list(project_id)
    if replay_id:
        replay = next((item for item in replays if item["id"] == replay_id), None)
    elif len(replays) == 1:
        replay = replays[0]
    else:
        replay = None
    if replay is None:
        return None, None
    extraction = request.app.state.db.extraction_latest(project_id, replay["id"])
    return replay, extraction


def _present(request: Request, video: dict[str, Any]) -> dict[str, Any]:
    mapping = request.app.state.db.mapping_get(video["id"])
    return {
        "id": video["id"],
        "projectId": video["project_id"],
        "replayId": video["replay_id"],
        "jobId": video["job_id"],
        "originalPath": video["original_path"],
        "enteredPath": video["entered_path"],
        "originalFilename": video["original_filename"],
        "copyPath": video["copy_path"],
        "sha256": video["sha256"],
        "sizeBytes": video["size_bytes"],
        "importedAt": video["imported_at"],
        "probe": video["probe"],
        "mapping": mapping,
    }


def _manifest(request: Request, project_id: str, video_id: str, *, restamp: bool) -> dict | None:
    project = _require_project(request, project_id)
    path = frames_dir(Path(project["workspace_dir"]), video_id) / "manifest.json"
    manifest = read_manifest(path)
    if manifest is None:
        return None
    mapping = request.app.state.db.mapping_get(video_id)
    if mapping is not None:
        apply_mapping(manifest, mapping)
        if restamp and manifest.get("complete") and not _sampling(request, project_id, video_id):
            write_manifest(path, manifest)
    return manifest


def _sampling(request: Request, project_id: str, video_id: str) -> bool:
    for job in request.app.state.db.job_list(project_id):
        if job["type"] != "ffmpeg_extract_frames":
            continue
        if job["status"] not in {"queued", "running", "cancel_requested"}:
            continue
        if job["payload"].get("video_id") in {None, video_id}:
            return True
    return False


def _inside_workspace(request: Request, project_id: str, path: Path) -> Path:
    project = _require_project(request, project_id)
    root = Path(project["workspace_dir"]).resolve()
    resolved = path.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise UserFacingError("그 파일은 프로젝트 폴더 밖에 있습니다.", code="unsafe_path") from exc
    return resolved


def load_saved_manifest(workspace: Path, video_id: str):
    return load_manifest_for_video(workspace, video_id)
