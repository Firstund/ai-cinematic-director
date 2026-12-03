"""Command line for Codex and for checking the running app.

The server must already be running (start.bat). This talks to it over HTTP.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

from cinematic_director.config import load_env_file, repo_root


def console() -> None:
    raise SystemExit(main())


def main(argv: list[str] | None = None) -> int:
    load_env_file(repo_root() / ".env")
    parser = argparse.ArgumentParser(
        prog="cinematic",
        description="AI 시네마틱 디렉터 Phase 3. 서버가 켜져 있어야 합니다.",
    )
    parser.add_argument("--api", default=None, help="서버 주소. 기본은 http://127.0.0.1:8765")
    parser.add_argument("--json", action="store_true", help="응답 JSON만 출력합니다.")
    sub = parser.add_subparsers(dest="command", required=True)

    health = sub.add_parser("health", help="서버가 켜져 있는지 확인합니다.")
    health.set_defaults(func=_health)

    lm = sub.add_parser("lmstudio", help="LM Studio 연결 상태를 확인합니다.")
    lm.set_defaults(func=_lmstudio)

    settings = sub.add_parser("settings", help="LM Studio 주소와 토큰")
    settings_sub = settings.add_subparsers(dest="settings_cmd", required=True)
    settings_get = settings_sub.add_parser("get")
    settings_get.set_defaults(func=_settings_get)
    settings_set = settings_sub.add_parser("set")
    settings_set.add_argument("--base-url", required=True)
    settings_set.add_argument("--model", default=None, help="LM Studio 모델 id. 예: qwen/qwen3-vl-8b")
    settings_set.add_argument("--api-key", default=None, help="비우면 자리표시자로 되돌립니다. 생략하면 유지합니다.")
    settings_set.set_defaults(func=_settings_set)

    lm_test = sub.add_parser("lm-test", help="저장한 주소와 모델로 짧은 응답을 받아 봅니다.")
    lm_test.set_defaults(func=_lm_test)

    projects = sub.add_parser("projects", help="프로젝트")
    projects_sub = projects.add_subparsers(dest="projects_cmd", required=True)
    projects_list = projects_sub.add_parser("list")
    projects_list.set_defaults(func=_projects_list)
    projects_create = projects_sub.add_parser("create")
    projects_create.add_argument("--name", required=True)
    projects_create.set_defaults(func=_projects_create)
    projects_get = projects_sub.add_parser("get")
    projects_get.add_argument("project_id")
    projects_get.set_defaults(func=_projects_get)
    projects_rename = projects_sub.add_parser("rename")
    projects_rename.add_argument("project_id")
    projects_rename.add_argument("--name", required=True)
    projects_rename.set_defaults(func=_projects_rename)
    projects_delete = projects_sub.add_parser("delete")
    projects_delete.add_argument("project_id")
    projects_delete.set_defaults(func=_projects_delete)

    replays = sub.add_parser("replays", help="리플레이 복사본")
    replays_sub = replays.add_subparsers(dest="replays_cmd", required=True)
    replays_list = replays_sub.add_parser("list")
    replays_list.add_argument("project_id")
    replays_list.set_defaults(func=_replays_list)
    replays_import = replays_sub.add_parser("import")
    replays_import.add_argument("project_id")
    replays_import.add_argument("--file", required=True, dest="source_path")
    replays_import.add_argument("--wait", action="store_true", help="작업이 끝날 때까지 SSE로 기다립니다.")
    replays_import.add_argument("--timeout", type=float, default=None)
    replays_import.set_defaults(func=_replays_import)

    jobs = sub.add_parser("jobs", help="작업")
    jobs_sub = jobs.add_subparsers(dest="jobs_cmd", required=True)
    jobs_list = jobs_sub.add_parser("list")
    jobs_list.add_argument("project_id")
    jobs_list.set_defaults(func=_jobs_list)
    jobs_get = jobs_sub.add_parser("get")
    jobs_get.add_argument("job_id")
    jobs_get.set_defaults(func=_jobs_get)
    jobs_logs = jobs_sub.add_parser("logs")
    jobs_logs.add_argument("job_id")
    jobs_logs.set_defaults(func=_jobs_logs)
    for name, func in (
        ("resume", _jobs_resume),
        ("retry", _jobs_retry),
        ("cancel", _jobs_cancel),
    ):
        item = jobs_sub.add_parser(name)
        item.add_argument("job_id")
        item.set_defaults(func=func)
    jobs_wait = jobs_sub.add_parser("wait", help="SSE로 작업이 끝날 때까지 기다립니다.")
    jobs_wait.add_argument("job_id")
    jobs_wait.add_argument("--timeout", type=float, default=None)
    jobs_wait.set_defaults(func=_jobs_wait)
    jobs_demo = jobs_sub.add_parser("demo")
    jobs_demo.add_argument("project_id")
    jobs_demo.add_argument("--wait", action="store_true")
    jobs_demo.add_argument("--timeout", type=float, default=None)
    jobs_demo.add_argument("--step-delay-ms", type=int, default=0)
    jobs_demo.set_defaults(func=_jobs_demo)

    extract = sub.add_parser("extract", help="복사본에서 플레이어와 사건을 추출합니다.")
    extract.add_argument("project_id")
    extract.add_argument("--replay", default=None)
    extract.add_argument("--wait", action="store_true")
    extract.add_argument("--timeout", type=float, default=None)
    extract.add_argument("--ignore-cache", action="store_true")
    extract.set_defaults(func=_extract)

    players = sub.add_parser("players", help="추출된 플레이어 목록")
    players.add_argument("project_id")
    players.add_argument("--replay", default=None)
    players.set_defaults(func=_players)

    timeline = sub.add_parser("timeline", help="구간과 리드 플레이어")
    timeline_sub = timeline.add_subparsers(dest="timeline_cmd", required=True)
    timeline_list = timeline_sub.add_parser("list")
    timeline_list.add_argument("project_id")
    timeline_list.add_argument("--replay", default=None)
    timeline_list.set_defaults(func=_timeline_list)
    timeline_add = timeline_sub.add_parser("add")
    timeline_add.add_argument("project_id")
    timeline_add.add_argument("--replay", required=True)
    timeline_add.add_argument("--start-ms", type=int, required=True)
    timeline_add.add_argument("--end-ms", type=int, required=True)
    timeline_add.add_argument("--label", default=None)
    timeline_add.add_argument("--lead", default=None)
    timeline_add.set_defaults(func=_timeline_add)
    timeline_update = timeline_sub.add_parser("update")
    timeline_update.add_argument("section_id")
    timeline_update.add_argument("--start-ms", type=int, default=None)
    timeline_update.add_argument("--end-ms", type=int, default=None)
    timeline_update.add_argument("--label", default=None)
    timeline_update.add_argument("--lead", default=None)
    timeline_update.add_argument("--clear-lead", action="store_true")
    timeline_update.set_defaults(func=_timeline_update)
    timeline_delete = timeline_sub.add_parser("delete")
    timeline_delete.add_argument("section_id")
    timeline_delete.set_defaults(func=_timeline_delete)
    timeline_split = timeline_sub.add_parser("split")
    timeline_split.add_argument("section_id")
    timeline_split.add_argument("--at-ms", type=int, default=None)
    timeline_split.set_defaults(func=_timeline_split)
    timeline_reset = timeline_sub.add_parser("reset", help="구간, 분석, 제안을 지우고 처음의 전체 구간으로 되돌립니다.")
    timeline_reset.add_argument("project_id")
    timeline_reset.add_argument("--replay", required=True)
    timeline_reset.set_defaults(func=_timeline_reset)
    timeline_restore = timeline_sub.add_parser("restore", help="구간 초기화 백업을 되돌립니다.")
    timeline_restore.add_argument("project_id")
    timeline_restore.add_argument("--replay", required=True)
    timeline_restore.add_argument("--version", type=int, default=None)
    timeline_restore.set_defaults(func=_timeline_restore)

    events = sub.add_parser("events", help="분석 프레임이 있으면 기록 사건을 화면과 맞춰 다듬습니다.")
    events_sub = events.add_subparsers(dest="events_cmd", required=True)
    events_show = events_sub.add_parser("show")
    events_show.add_argument("project_id")
    events_show.add_argument("--replay", required=True)
    events_show.set_defaults(func=_events_show)
    events_refine = events_sub.add_parser("refine", help="영상과 함께 사건을 다시 추출합니다. 원본 기록은 유지합니다.")
    events_refine.add_argument("project_id")
    events_refine.add_argument("--replay", required=True)
    events_refine.add_argument("--wait", action="store_true")
    events_refine.add_argument("--timeout", type=float, default=None)
    events_refine.set_defaults(func=_events_refine)
    events_revert = events_sub.add_parser("revert", help="다듬은 사건을 끄고 기록 사건만 다시 씁니다.")
    events_revert.add_argument("project_id")
    events_revert.add_argument("--replay", required=True)
    events_revert.set_defaults(func=_events_revert)

    segment = sub.add_parser("segment", help="게임 기록과 화면 변화로 사건 구간을 나눕니다. 잠긴 구간은 유지합니다.")
    segment.add_argument("project_id")
    segment.add_argument("--replay", required=True)
    segment.add_argument("--wait", action="store_true")
    segment.add_argument("--timeout", type=float, default=None)
    segment.set_defaults(func=_segment)

    analyze = sub.add_parser("analyze", help="구간을 LM Studio로 분석합니다. MP4는 보내지 않습니다.")
    analyze.add_argument("project_id")
    analyze.add_argument("--replay", required=True)
    analyze.add_argument("--video", default=None)
    analyze.add_argument("--sections", default="all", help="all 또는 쉼표로 구분한 구간 id")
    analyze.add_argument("--wait", action="store_true")
    analyze.add_argument("--timeout", type=float, default=None)
    analyze.set_defaults(func=_analyze)

    proposals = sub.add_parser("proposals", help="AI 경계 제안")
    proposals_sub = proposals.add_subparsers(dest="proposals_cmd", required=True)
    proposals_list = proposals_sub.add_parser("list")
    proposals_list.add_argument("project_id")
    proposals_list.add_argument("--replay", required=True)
    proposals_list.set_defaults(func=_proposals_list)
    proposals_accept = proposals_sub.add_parser("accept")
    proposals_accept.add_argument("proposal_id")
    proposals_accept.set_defaults(func=_proposals_accept)
    proposals_reject = proposals_sub.add_parser("reject")
    proposals_reject.add_argument("proposal_id")
    proposals_reject.set_defaults(func=_proposals_reject)

    directing = sub.add_parser("directing", help="촬영 구간 JSON. ReplayMod 형식이 아닙니다.")
    directing_sub = directing.add_subparsers(dest="directing_cmd", required=True)
    directing_export = directing_sub.add_parser("export")
    directing_export.add_argument("project_id")
    directing_export.add_argument("--replay", default=None)
    directing_export.set_defaults(func=_directing_export)

    videos = sub.add_parser("videos", help="분석 영상 복사본")
    videos_sub = videos.add_subparsers(dest="videos_cmd", required=True)
    videos_list = videos_sub.add_parser("list")
    videos_list.add_argument("project_id")
    videos_list.set_defaults(func=_videos_list)
    videos_import = videos_sub.add_parser("import")
    videos_import.add_argument("project_id")
    videos_import.add_argument("--file", required=True, dest="source_path")
    videos_import.add_argument("--replay", default=None)
    videos_import.add_argument("--wait", action="store_true")
    videos_import.add_argument("--timeout", type=float, default=None)
    videos_import.set_defaults(func=_videos_import)
    videos_probe = videos_sub.add_parser("probe")
    videos_probe.add_argument("project_id")
    videos_probe.add_argument("--video", required=True)
    videos_probe.set_defaults(func=_videos_probe)

    frames = sub.add_parser("frames", help="분석 프레임")
    frames_sub = frames.add_subparsers(dest="frames_cmd", required=True)
    frames_extract = frames_sub.add_parser("extract")
    frames_extract.add_argument("project_id")
    frames_extract.add_argument("--video", default=None)
    frames_extract.add_argument("--interval-ms", type=int, default=None)
    frames_extract.add_argument("--fps", type=float, default=None)
    frames_extract.add_argument("--max-width", type=int, default=None)
    frames_extract.add_argument("--max-height", type=int, default=None)
    frames_extract.add_argument("--frames-per-chunk", type=int, default=None)
    frames_extract.add_argument("--wait", action="store_true")
    frames_extract.add_argument("--timeout", type=float, default=None)
    frames_extract.set_defaults(func=_frames_extract)
    frames_manifest = frames_sub.add_parser("manifest")
    frames_manifest.add_argument("project_id")
    frames_manifest.add_argument("--video", required=True)
    frames_manifest.set_defaults(func=_frames_manifest)

    sync = sub.add_parser("sync", help="같은 시각의 영상과 게임 데이터")
    sync_sub = sync.add_subparsers(dest="sync_cmd", required=True)
    sync_show = sync_sub.add_parser("show")
    sync_show.add_argument("project_id")
    sync_show.add_argument("--video", default=None)
    sync_show.add_argument("--replay", default=None)
    sync_show.add_argument("--video-ms", type=float, default=None)
    sync_show.add_argument("--replay-ms", type=float, default=None)
    sync_show.add_argument("--window-ms", type=int, default=1500)
    sync_show.set_defaults(func=_sync_show)
    sync_set = sync_sub.add_parser("set", help="시작 차이와 배속을 직접 저장합니다.")
    sync_set.add_argument("project_id")
    sync_set.add_argument("--video", required=True)
    sync_set.add_argument("--offset-ms", type=float, required=True)
    sync_set.add_argument("--speed", type=float, required=True)
    sync_set.add_argument("--replay", default=None)
    sync_set.set_defaults(func=_sync_set)
    sync_mark = sync_sub.add_parser("mark", help="화면 한 순간을 리플레이 시각에 맞춥니다. 배속은 1입니다.")
    sync_mark.add_argument("project_id")
    sync_mark.add_argument("--video", required=True)
    sync_mark.add_argument("--video-ms", type=float, required=True)
    sync_mark.add_argument("--replay-ms", type=float, required=True)
    sync_mark.set_defaults(func=_sync_mark)
    sync_align = sync_sub.add_parser("align", help="두 점으로 시작 차이와 배속을 맞춥니다.")
    sync_align.add_argument("project_id")
    sync_align.add_argument("--video", required=True)
    sync_align.add_argument("--video-a", type=float, required=True)
    sync_align.add_argument("--replay-a", type=float, required=True)
    sync_align.add_argument("--video-b", type=float, required=True)
    sync_align.add_argument("--replay-b", type=float, required=True)
    sync_align.set_defaults(func=_sync_align)
    sync_reset = sync_sub.add_parser("reset")
    sync_reset.add_argument("project_id")
    sync_reset.add_argument("--video", required=True)
    sync_reset.set_defaults(func=_sync_reset)

    analysis = sub.add_parser("analysis-replay", help="뒤에서 따라가는 분석용 리플레이 복사본")
    analysis_sub = analysis.add_subparsers(dest="analysis_cmd", required=True)
    analysis_create = analysis_sub.add_parser("create")
    analysis_create.add_argument("project_id")
    analysis_create.add_argument("--replay", default=None)
    analysis_create.add_argument("--distance", type=float, default=None)
    analysis_create.add_argument("--height", type=float, default=None)
    analysis_create.add_argument("--interval-ms", type=int, default=None)
    analysis_create.add_argument("--wait", action="store_true")
    analysis_create.add_argument("--timeout", type=float, default=None)
    analysis_create.set_defaults(func=_analysis_create)
    analysis_list = analysis_sub.add_parser("list")
    analysis_list.add_argument("project_id")
    analysis_list.set_defaults(func=_analysis_list)
    analysis_download = analysis_sub.add_parser("download")
    analysis_download.add_argument("project_id")
    analysis_download.add_argument("--id", dest="export_id", default=None)
    analysis_download.add_argument("--out", required=True)
    analysis_download.set_defaults(func=_analysis_download)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except httpx.HTTPError as exc:
        print(
            "서버에 연결하지 못했습니다. start.bat 으로 프로그램을 먼저 켜 주세요.\n" + str(exc),
            file=sys.stderr,
        )
        return 1
    except CliError as exc:
        if args.json and exc.body is not None:
            print(json.dumps(exc.body, ensure_ascii=False))
        else:
            print(exc.message, file=sys.stderr)
        return exc.code


class CliError(Exception):
    def __init__(self, message: str, code: int = 1, body: Any = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.body = body


def _api(args: argparse.Namespace) -> str:
    if args.api:
        return args.api.rstrip("/")
    env = os.environ.get("CINEMATIC_API")
    if env:
        return env.rstrip("/")
    port = os.environ.get("CINEMATIC_PORT", "8765")
    return f"http://127.0.0.1:{port}"


def _request(args: argparse.Namespace, method: str, path: str, body: dict | None = None) -> Any:
    response = httpx.request(method, _api(args) + path, json=body, timeout=30)
    if response.status_code >= 400:
        try:
            payload = response.json()
        except ValueError:
            payload = {"detail": response.text[:500]}
        detail = payload.get("detail") if isinstance(payload, dict) else response.text
        raise CliError(str(detail or response.status_code), code=1, body=payload)
    if response.status_code == 204 or not response.content:
        return None
    return response.json()


def _emit(args: argparse.Namespace, payload: Any, lines: list[str]) -> int:
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        for line in lines:
            print(line)
    return 0


def _health(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", "/api/health")
    return _emit(args, payload, [f"서버가 켜져 있습니다. Phase {payload.get('phase')} ({payload.get('version')})"])


def _lmstudio(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", "/api/lmstudio/status")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
        return 0 if payload.get("reachable") else 2
    print(f"주소: {payload.get('base_url')}")
    print("연결: " + ("됨" if payload.get("reachable") else "안 됨"))
    vision = payload.get("vision_model_loaded")
    if vision is True:
        print(f"비전 모델 로드: 예 ({payload.get('selected_vision_model')})")
    elif vision is False:
        print("비전 모델 로드: 아니오")
    else:
        print("비전 모델 로드: 알 수 없음")
    if payload.get("context_length_exposed"):
        print(f"로드된 컨텍스트 길이: {payload.get('loaded_context_length')}")
    else:
        print("로드된 컨텍스트 길이: API가 알려주지 않음")
    for note in payload.get("notes") or []:
        print(f"- {note}")
    return 0 if payload.get("reachable") else 2


def _settings_get(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", "/api/settings")
    return _emit(
        args,
        payload,
        [
            f"주소: {payload.get('lm_studio_base_url')}",
            f"모델: {payload.get('lm_studio_model')}",
            f"토큰: {payload.get('api_key_mode')}",
        ],
    )


def _settings_set(args: argparse.Namespace) -> int:
    body: dict[str, Any] = {"lm_studio_base_url": args.base_url}
    if args.api_key is not None:
        body["lm_studio_api_key"] = args.api_key
    if getattr(args, "model", None):
        body["lm_studio_model"] = args.model
    payload = _request(args, "PUT", "/api/settings", body)
    return _emit(args, payload, ["저장했습니다.", f"주소: {payload.get('lm_studio_base_url')}"])


def _projects_list(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", "/api/projects")
    lines = [f"{item['id']}  {item['name']}" for item in payload] or ["프로젝트가 없습니다."]
    return _emit(args, payload, lines)


def _projects_create(args: argparse.Namespace) -> int:
    payload = _request(args, "POST", "/api/projects", {"name": args.name})
    return _emit(args, payload, [f"만들었습니다. {payload['id']}  {payload['name']}"])


def _projects_get(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/projects/{args.project_id}")
    return _emit(args, payload, [f"{payload['id']}  {payload['name']}", payload["workspace_dir"]])


def _projects_rename(args: argparse.Namespace) -> int:
    payload = _request(args, "PATCH", f"/api/projects/{args.project_id}", {"name": args.name})
    return _emit(args, payload, [f"이름을 바꿨습니다. {payload['name']}"])


def _projects_delete(args: argparse.Namespace) -> int:
    payload = _request(args, "DELETE", f"/api/projects/{args.project_id}")
    return _emit(args, payload, ["프로젝트를 삭제했습니다. 원본 리플레이 파일은 그대로입니다."])


def _replays_list(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/projects/{args.project_id}/replays")
    lines = [f"{item['id']}  {item['sha256']}  {item['original_path']}" for item in payload] or ["가져온 리플레이가 없습니다."]
    return _emit(args, payload, lines)


def _replays_import(args: argparse.Namespace) -> int:
    payload = _request(
        args,
        "POST",
        f"/api/projects/{args.project_id}/replays",
        {"source_path": args.source_path},
    )
    if args.wait:
        return _wait(args, payload["id"])
    return _emit(args, payload, [f"가져오기 작업을 시작했습니다. {payload['id']}"])


def _jobs_list(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/projects/{args.project_id}/jobs")
    lines = [f"{item['id']}  {item['type']}  {item['status']}" for item in payload] or ["작업이 없습니다."]
    return _emit(args, payload, lines)


def _jobs_get(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/jobs/{args.job_id}")
    return _emit(args, payload, [f"{payload['type']}  {payload['status']}", payload.get("error") or ""])


def _jobs_logs(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/jobs/{args.job_id}/logs")
    lines = [f"[{item['level']}] {item['message']}" for item in payload]
    return _emit(args, payload, lines or ["로그가 없습니다."])


def _jobs_resume(args: argparse.Namespace) -> int:
    payload = _request(args, "POST", f"/api/jobs/{args.job_id}/resume")
    return _emit(args, payload, [f"이어서 실행합니다. {payload['status']}"])


def _jobs_retry(args: argparse.Namespace) -> int:
    payload = _request(args, "POST", f"/api/jobs/{args.job_id}/retry")
    return _emit(args, payload, [f"처음부터 다시 실행합니다. {payload['status']}"])


def _jobs_cancel(args: argparse.Namespace) -> int:
    payload = _request(args, "POST", f"/api/jobs/{args.job_id}/cancel")
    return _emit(args, payload, [f"취소 상태: {payload['status']}"])


def _jobs_demo(args: argparse.Namespace) -> int:
    payload = _request(
        args,
        "POST",
        f"/api/projects/{args.project_id}/jobs",
        {"type": "demo", "payload": {"step_delay_ms": args.step_delay_ms}},
    )
    if args.wait:
        return _wait(args, payload["id"])
    return _emit(args, payload, [f"데모 작업을 시작했습니다. {payload['id']}"])


def _jobs_wait(args: argparse.Namespace) -> int:
    return _wait(args, args.job_id)


def _replay_query(replay_id: str | None) -> str:
    if not replay_id:
        return ""
    return "?replay_id=" + replay_id


def _extract(args: argparse.Namespace) -> int:
    payload: dict[str, Any] = {}
    if args.replay:
        payload["replay_id"] = args.replay
    if args.ignore_cache:
        payload["ignore_cache"] = True
    job = _request(
        args,
        "POST",
        f"/api/projects/{args.project_id}/jobs",
        {"type": "replaystudio_extract", "payload": payload},
    )
    if args.wait:
        return _wait(args, job["id"])
    return _emit(args, job, [f"추출 작업을 시작했습니다. {job['id']}"])


def _players(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/projects/{args.project_id}/players{_replay_query(args.replay)}")
    lines = []
    for player in payload.get("players") or []:
        name = player.get("name") or "(이름 없음)"
        role = "녹화" if player.get("role") == "recorder" else "다른 플레이어"
        lines.append(f"{name}  {role}  uuid={player.get('uuid')}  entity={player.get('entityId')}")
        spans = player.get("positionSpans") or []
        if spans:
            rendered = ", ".join(f"{item['startMs']}–{item['endMs']}ms" for item in spans)
            lines.append(f"  위치 기록: {rendered}")
        else:
            lines.append("  재생 중 위치 기록 없음")
    return _emit(args, payload, lines or ["플레이어가 없습니다."])


def _timeline_list(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/projects/{args.project_id}/timeline{_replay_query(args.replay)}")
    lines = [payload.get("note") or ""]
    for section in payload.get("sections") or []:
        lead = section.get("lead") or {}
        lines.append(
            f"{section['id']}  {section['startMs']}–{section['endMs']}ms  {section['label']}  "
            f"lead={lead.get('name') or section.get('leadPlayerUuid')}  {section.get('leadCoverage')}"
        )
    return _emit(args, payload, lines or ["구간이 없습니다."])


def _timeline_add(args: argparse.Namespace) -> int:
    payload = _request(
        args,
        "POST",
        f"/api/projects/{args.project_id}/timeline/sections",
        {
            "replay_id": args.replay,
            "start_ms": args.start_ms,
            "end_ms": args.end_ms,
            "label": args.label,
            "lead_player_uuid": args.lead,
        },
    )
    return _emit(args, payload, ["구간을 추가했습니다."])


def _timeline_update(args: argparse.Namespace) -> int:
    body: dict[str, Any] = {"clear_lead": bool(args.clear_lead)}
    if args.start_ms is not None:
        body["start_ms"] = args.start_ms
    if args.end_ms is not None:
        body["end_ms"] = args.end_ms
    if args.label is not None:
        body["label"] = args.label
    if args.lead is not None:
        body["lead_player_uuid"] = args.lead
    payload = _request(args, "PATCH", f"/api/timeline/sections/{args.section_id}", body)
    return _emit(args, payload, ["구간을 고쳤습니다."])


def _timeline_delete(args: argparse.Namespace) -> int:
    payload = _request(args, "DELETE", f"/api/timeline/sections/{args.section_id}")
    return _emit(args, payload, ["구간을 지웠습니다."])


def _timeline_split(args: argparse.Namespace) -> int:
    payload = _request(args, "POST", f"/api/timeline/sections/{args.section_id}/split", {"at_ms": args.at_ms})
    return _emit(args, payload, ["구간을 나눴습니다."])


def _analysis_create(args: argparse.Namespace) -> int:
    body: dict[str, Any] = {}
    if args.replay:
        body["replay_id"] = args.replay
    if args.distance is not None:
        body["distance"] = args.distance
    if args.height is not None:
        body["height"] = args.height
    if args.interval_ms is not None:
        body["interval_ms"] = args.interval_ms
    payload = _request(args, "POST", f"/api/projects/{args.project_id}/analysis-replays", body)
    if args.wait:
        return _wait(args, payload["id"])
    return _emit(args, payload, [f"분석용 리플레이 만들기를 시작했습니다. {payload['id']}"])


def _analysis_list(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/projects/{args.project_id}/analysis-replays")
    lines = [
        f"{item['id']}  {item['filename']}  키프레임 {item.get('summary', {}).get('cameraKeyframes')}"
        for item in payload
    ]
    return _emit(args, payload, lines or ["만든 분석용 리플레이가 없습니다."])


def _analysis_download(args: argparse.Namespace) -> int:
    exports = _request(args, "GET", f"/api/projects/{args.project_id}/analysis-replays")
    if args.export_id:
        chosen = next((item for item in exports if item["id"] == args.export_id), None)
    else:
        chosen = exports[0] if len(exports) == 1 else None
        if len(exports) > 1:
            raise CliError("분석용 리플레이가 여러 개입니다. --id 로 지정해 주세요.")
    if chosen is None:
        raise CliError("받을 분석용 리플레이가 없습니다.")
    destination = Path(args.out)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with httpx.stream("GET", _api(args) + chosen["downloadUrl"], timeout=None) as response:
        if response.status_code >= 400:
            body = response.read().decode("utf-8", errors="replace")
            raise CliError(body[:500] or str(response.status_code))
        with destination.open("wb") as handle:
            for chunk in response.iter_bytes():
                handle.write(chunk)
    return _emit(args, chosen, [f"저장했습니다. {destination}"])


def _videos_list(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/projects/{args.project_id}/videos")
    lines = []
    for item in payload:
        probe = item.get("probe") or {}
        lines.append(
            f"{item['id']}  {probe.get('width')}x{probe.get('height')}  "
            f"{probe.get('durationMs')}ms  {item.get('originalFilename')}"
        )
    return _emit(args, payload, lines or ["가져온 분석 영상이 없습니다."])


def _videos_import(args: argparse.Namespace) -> int:
    body: dict[str, Any] = {"source_path": args.source_path}
    if args.replay:
        body["replay_id"] = args.replay
    payload = _request(args, "POST", f"/api/projects/{args.project_id}/videos", body)
    if args.wait:
        return _wait(args, payload["id"])
    return _emit(args, payload, [f"영상 가져오기를 시작했습니다. {payload['id']}"])


def _videos_probe(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/projects/{args.project_id}/videos/{args.video}")
    probe = payload.get("probe") or {}
    lines = [
        f"파일: {payload.get('originalFilename')}",
        f"길이: {probe.get('durationMs')}밀리초",
        f"초당 프레임: {probe.get('fps')}",
        f"해상도: {probe.get('width')}x{probe.get('height')}",
        f"코덱: {probe.get('codec')}",
    ]
    return _emit(args, payload, lines)


def _frames_extract(args: argparse.Namespace) -> int:
    if not args.video:
        videos = _request(args, "GET", f"/api/projects/{args.project_id}/videos")
        if len(videos) != 1:
            raise CliError("영상이 하나가 아닙니다. --video 로 지정해 주세요.")
        video_id = videos[0]["id"]
    else:
        video_id = args.video
    body: dict[str, Any] = {}
    if args.interval_ms is not None:
        body["interval_ms"] = args.interval_ms
    if args.fps is not None:
        body["fps"] = args.fps
    if args.max_width is not None:
        body["max_width"] = args.max_width
    if args.max_height is not None:
        body["max_height"] = args.max_height
    if args.frames_per_chunk is not None:
        body["frames_per_chunk"] = args.frames_per_chunk
    payload = _request(args, "POST", f"/api/projects/{args.project_id}/videos/{video_id}/frames", body)
    if args.wait:
        return _wait(args, payload["id"])
    return _emit(args, payload, [f"프레임 뽑기를 시작했습니다. {payload['id']}"])


def _frames_manifest(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/projects/{args.project_id}/videos/{args.video}/frames")
    lines = [
        f"프레임 {payload.get('frameCount')}장, 묶음 {len(payload.get('chunks') or [])}개, "
        f"완료={payload.get('complete')}"
    ]
    return _emit(args, payload, lines)


def _sync_query(args: argparse.Namespace) -> str:
    from urllib.parse import urlencode

    pairs = []
    if args.video:
        pairs.append(("video_id", args.video))
    if getattr(args, "replay", None):
        pairs.append(("replay_id", args.replay))
    if args.video_ms is not None:
        pairs.append(("video_time_ms", args.video_ms))
    if args.replay_ms is not None:
        pairs.append(("replay_time_ms", args.replay_ms))
    if args.window_ms is not None:
        pairs.append(("window_ms", args.window_ms))
    encoded = urlencode(pairs)
    return ("?" + encoded) if encoded else ""


def _sync_show(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/projects/{args.project_id}/sync{_sync_query(args)}")
    lead = payload.get("lead") or {}
    position = payload.get("position") or {}
    lines = [
        f"영상 {payload.get('videoTimeMs')}ms → 리플레이 {payload.get('replayTimeMs')}ms",
        f"리드: {lead.get('name') or lead.get('uuid') or '없음'}",
    ]
    if position:
        lines.append(
            f"위치 t={position.get('t')} x={position.get('x')} y={position.get('y')} z={position.get('z')}"
        )
    else:
        lines.append(payload.get("positionNote") or "위치 없음")
    section = payload.get("section")
    if section:
        lines.append(f"구간: {section.get('label')} {section.get('startMs')}–{section.get('endMs')}ms")
    lines.append(f"주변 사건 {len(payload.get('events') or [])}개")
    return _emit(args, payload, lines)


def _sync_put(args: argparse.Namespace, body: dict[str, Any]) -> int:
    payload = _request(args, "PUT", f"/api/projects/{args.project_id}/videos/{args.video}/mapping", body)
    return _emit(
        args,
        payload,
        [f"저장했습니다. 시작 차이 {payload.get('offsetMs')}ms, 배속 {payload.get('speed')}, 방법 {payload.get('method')}"],
    )


def _sync_set(args: argparse.Namespace) -> int:
    body: dict[str, Any] = {"offset_ms": args.offset_ms, "speed": args.speed}
    if args.replay:
        body["replay_id"] = args.replay
    return _sync_put(args, body)


def _sync_mark(args: argparse.Namespace) -> int:
    return _sync_put(
        args,
        {"points": [{"video_ms": args.video_ms, "replay_ms": args.replay_ms}], "speed": 1},
    )


def _sync_align(args: argparse.Namespace) -> int:
    return _sync_put(
        args,
        {
            "points": [
                {"video_ms": args.video_a, "replay_ms": args.replay_a},
                {"video_ms": args.video_b, "replay_ms": args.replay_b},
            ]
        },
    )


def _sync_reset(args: argparse.Namespace) -> int:
    return _sync_put(args, {"reset": True})


def _lm_test(args: argparse.Namespace) -> int:
    payload = _request(args, "POST", "/api/lmstudio/test")
    return _emit(args, payload, [payload.get("detail") or ""])


def _timeline_reset(args: argparse.Namespace) -> int:
    payload = _request(
        args,
        "POST",
        f"/api/projects/{args.project_id}/timeline/reset",
        {"replay_id": args.replay},
    )
    return _emit(
        args,
        payload,
        [
            f"백업 v{payload.get('backupVersion')} 을 남겼습니다.",
            f"지운 구간 {payload.get('deletedSections')}개, 잠긴 구간 {payload.get('deletedLocked')}개.",
        ],
    )


def _timeline_restore(args: argparse.Namespace) -> int:
    body: dict[str, Any] = {"replay_id": args.replay}
    if args.version is not None:
        body["version"] = args.version
    payload = _request(args, "POST", f"/api/projects/{args.project_id}/timeline/restore", body)
    return _emit(
        args,
        payload,
        [f"백업 v{payload.get('backupVersion')} 을 되돌렸습니다. 구간 {payload.get('restoredSections')}개."],
    )


def _events_show(args: argparse.Namespace) -> int:
    payload = _request(
        args,
        "GET",
        f"/api/projects/{args.project_id}/events/refinement?replay_id={args.replay}",
    )
    lines = [payload.get("notice") or "다듬은 사건이 없습니다. 기록 사건을 그대로 씁니다."]
    for item in payload.get("events") or []:
        lines.append(
            f"{item.get('t')}ms {item.get('label')} {item.get('provenanceLabel')} {item.get('confidence')} {item.get('reason')}"
        )
    return _emit(args, payload, lines)


def _events_refine(args: argparse.Namespace) -> int:
    payload = _request(
        args,
        "POST",
        f"/api/projects/{args.project_id}/events/refine-job",
        {"replay_id": args.replay},
    )
    if args.wait:
        return _wait(args, payload["id"])
    return _emit(args, payload, [f"사건 다듬기를 시작했습니다. {payload['id']}"])


def _events_revert(args: argparse.Namespace) -> int:
    payload = _request(
        args,
        "POST",
        f"/api/projects/{args.project_id}/events/refinement/revert",
        {"replay_id": args.replay},
    )
    return _emit(args, payload, ["다듬은 사건을 껐습니다. 기록 사건을 그대로 씁니다. 저장본은 폴더에 남아 있습니다."])


def _segment(args: argparse.Namespace) -> int:
    payload = _request(
        args,
        "POST",
        f"/api/projects/{args.project_id}/timeline/segment-job",
        {"replay_id": args.replay},
    )
    if args.wait:
        return _wait(args, payload["id"])
    return _emit(args, payload, [f"구간 나누기를 시작했습니다. {payload['id']}"])


def _analyze(args: argparse.Namespace) -> int:
    body: dict[str, Any] = {"replay_id": args.replay}
    if args.video:
        body["video_id"] = args.video
    if args.sections and args.sections != "all":
        body["section_ids"] = [part.strip() for part in args.sections.split(",") if part.strip()]
    payload = _request(args, "POST", f"/api/projects/{args.project_id}/analyze", body)
    if args.wait:
        return _wait(args, payload["id"])
    return _emit(args, payload, [f"AI 분석을 시작했습니다. {payload['id']}"])


def _proposals_list(args: argparse.Namespace) -> int:
    payload = _request(
        args,
        "GET",
        f"/api/projects/{args.project_id}/analyses?replay_id={args.replay}",
    )
    lines = []
    for item in payload.get("proposals") or []:
        lines.append(f"{item['id']}  {item['action']}  {item['status']}  {item['sectionId']}")
    return _emit(args, payload, lines or ["제안이 없습니다."])


def _proposals_accept(args: argparse.Namespace) -> int:
    payload = _request(args, "POST", f"/api/boundary-proposals/{args.proposal_id}/accept")
    return _emit(args, payload, ["제안을 적용했습니다. 그 구간은 잠깁니다."])


def _proposals_reject(args: argparse.Namespace) -> int:
    payload = _request(args, "POST", f"/api/boundary-proposals/{args.proposal_id}/reject")
    return _emit(args, payload, ["제안을 거절했습니다. 구간은 그대로입니다."])


def _directing_export(args: argparse.Namespace) -> int:
    payload = _request(args, "GET", f"/api/projects/{args.project_id}/timeline{_replay_query(args.replay)}")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
        return 0
    print(payload.get("note"))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _wait(args: argparse.Namespace, job_id: str) -> int:
    url = _api(args) + f"/api/jobs/{job_id}/events"
    timeout = args.timeout if getattr(args, "timeout", None) else None
    event_name = None
    data_lines: list[str] = []
    final: dict[str, Any] | None = None
    with httpx.stream("GET", url, timeout=timeout) as response:
        if response.status_code >= 400:
            body = response.read().decode("utf-8", errors="replace")
            raise CliError(body[:500] or str(response.status_code))
        for line in response.iter_lines():
            if line == "":
                if event_name and data_lines:
                    raw = "\n".join(data_lines)
                    try:
                        payload = json.loads(raw)
                    except json.JSONDecodeError:
                        payload = {"raw": raw}
                    if not args.json and event_name == "log" and isinstance(payload, dict):
                        print(f"[{payload.get('level')}] {payload.get('message')}")
                    if event_name == "done" and isinstance(payload, dict):
                        final = payload
                        break
                event_name = None
                data_lines = []
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
    if final is None:
        raise CliError("작업 스트림이 끝나기 전에 연결이 끊겼습니다.")
    status = final.get("status")
    if args.json:
        print(json.dumps(final, ensure_ascii=False))
    else:
        print(f"작업 상태: {status}")
        if final.get("error"):
            print(final["error"])
    return 0 if status == "succeeded" else 1
