"""Build a follow-cam .mcpr for the user to render in Replay Mod.

The project copy and the original recording are not modified.
"""

from __future__ import annotations

import json
from pathlib import Path

from cinematic_director.analysis_camera import (
    OCCLUSION_NOTE,
    build_analysis_timeline,
    count_cuts,
    normalize_options,
    timeline_summary,
)
from cinematic_director.analysis_mcpr import read_duration_ms, write_analysis_mcpr
from cinematic_director.db import new_id
from cinematic_director.errors import UserFacingError
from cinematic_director.replay_files import sha256_file


class _Resolve:
    name = "resolve_source"
    label = "복사본과 추출 확인"

    def run(self, ctx) -> dict:
        replay = _replay(ctx)
        copy = Path(replay["copy_path"]).resolve()
        workspace = ctx.workspace.resolve()
        try:
            copy.relative_to(workspace)
        except ValueError as exc:
            raise UserFacingError("복사본이 프로젝트 폴더 밖에 있습니다. 원본은 열지 않았습니다.") from exc
        if copy == Path(replay["original_path"]).resolve():
            raise UserFacingError("복사본 경로가 원본과 같습니다. 원본은 열지 않았습니다.")
        digest = sha256_file(copy)
        if digest != replay["sha256"]:
            raise UserFacingError("복사본 해시가 가져올 때와 다릅니다. 원본은 열지 않았습니다.")
        extraction = ctx.db.extraction_latest(ctx.project_id, replay["id"])
        if extraction is None:
            raise UserFacingError("먼저 플레이어와 사건을 추출해 주세요.")
        options = normalize_options(
            ctx.payload.get("distance"),
            ctx.payload.get("height"),
            ctx.payload.get("interval_ms"),
        )
        ctx.log("info", f"복사본을 확인했습니다. sha256={digest}")
        if options["distance"] > 8:
            ctx.log("warning", OCCLUSION_NOTE)
        return {
            "replay_id": replay["id"],
            "copy_path": str(copy),
            "sha256": digest,
            "original_filename": replay["original_filename"],
            "output_dir": extraction["output_dir"],
            **options,
        }


class _Write:
    name = "write_analysis_replay"
    label = "분석용 리플레이 만들기"

    def run(self, ctx) -> dict:
        previous = _previous(ctx, "resolve_source")
        source = Path(previous["copy_path"])
        duration_ms = read_duration_ms(source)
        samples, deaths = _follow_inputs(Path(previous["output_dir"]))
        timeline = build_analysis_timeline(
            samples,
            duration_ms=duration_ms,
            distance=float(previous["distance"]),
            height=float(previous["height"]),
            interval_ms=int(previous["intervalMs"]),
            death_times_ms=deaths,
        )
        cuts = count_cuts(samples, deaths, duration_ms)
        summary = timeline_summary(timeline, cuts=cuts)
        summary.update(
            {
                "distance": previous["distance"],
                "height": previous["height"],
                "intervalMs": previous["intervalMs"],
                "sourceSha256": previous["sha256"],
            }
        )
        stem = Path(previous["original_filename"]).stem
        dest = ctx.workspace / "exports" / f"{stem}_analysis_follow.mcpr"
        try:
            dest.resolve().relative_to(ctx.workspace.resolve())
        except ValueError as exc:
            raise UserFacingError("분석용 파일 경로가 프로젝트 폴더 밖입니다.") from exc
        ctx.log(
            "info",
            f"뒤에서 {previous['distance']:g}칸, 위로 {previous['height']:g}칸, "
            f"{previous['intervalMs']}밀리초마다 키프레임입니다. 끊김 {cuts}곳.",
        )

        def on_progress(done: int, total: int) -> None:
            if ctx.cancelled():
                from cinematic_director.errors import JobCancelled

                raise JobCancelled()
            ctx.report(done, total, "리플레이 복사본을 만들고 있습니다.")

        write_analysis_mcpr(source, dest, timeline, on_progress=on_progress)
        if sha256_file(source) != previous["sha256"]:
            dest.unlink(missing_ok=True)
            raise UserFacingError("원본 복사본의 해시가 바뀌었습니다. 만든 파일은 지웠습니다.")
        export_id = new_id()
        ctx.db.analysis_insert(
            export_id,
            ctx.project_id,
            previous["replay_id"],
            ctx.job_id,
            str(dest),
            sha256_file(dest),
            dest.stat().st_size,
            previous["sha256"],
            {
                "distance": previous["distance"],
                "height": previous["height"],
                "intervalMs": previous["intervalMs"],
            },
            summary,
        )
        ctx.detail(f"키프레임 {summary['cameraKeyframes']}개")
        ctx.log("info", "분석용 리플레이를 만들었습니다. 원본과 프로젝트 복사본은 그대로입니다.")
        ctx.log("info", "Replay Mod에서 720p, 초당 10~15장, 배속 1로 렌더하면 영상 시각과 리플레이 시각이 같습니다.")
        return {
            "export_id": export_id,
            "filename": dest.name,
            "replay_id": previous["replay_id"],
            "cameraKeyframes": summary["cameraKeyframes"],
            "cuts": cuts,
            "durationMs": duration_ms,
            "distance": previous["distance"],
            "height": previous["height"],
            "intervalMs": previous["intervalMs"],
        }


class AnalysisReplayJob:
    job_type = "analysis_replay"
    label = "분석용 렌더 리플레이"
    summary = (
        "프로젝트 복사본을 다시 복사해, 녹화한 사람을 뒤에서 따라가는 카메라 경로만 넣습니다. "
        "원본 .mcpr 과 프로젝트에 둔 복사본은 바꾸지 않습니다."
    )

    def steps(self, payload: dict) -> list:
        del payload
        return [_Resolve(), _Write()]


def _replay(ctx) -> dict:
    replays = ctx.db.replay_list(ctx.project_id)
    replay_id = ctx.payload.get("replay_id")
    if replay_id:
        found = next((item for item in replays if item["id"] == replay_id), None)
        if found is None:
            raise UserFacingError("그 리플레이 복사본이 이 프로젝트에 없습니다.")
        return found
    if len(replays) == 1:
        return replays[0]
    if not replays:
        raise UserFacingError("먼저 리플레이 파일을 가져와 주세요.")
    raise UserFacingError("리플레이가 여러 개입니다. 어느 파일인지 지정해 주세요.")


def _follow_inputs(output_dir: Path) -> tuple[list, list[int]]:
    players_path = output_dir / "players.json"
    if not players_path.is_file():
        raise UserFacingError("추출된 players.json 이 없습니다. 추출을 다시 해 주세요.")
    document = json.loads(players_path.read_text(encoding="utf-8"))
    players = list(document.get("players") or [])
    recorder = next((item for item in players if item.get("role") == "recorder"), None)
    if recorder is None:
        raise UserFacingError("녹화한 사람을 찾지 못했습니다.")
    entity = recorder.get("entityId")
    deaths: list[int] = []
    events_path = output_dir / "events.jsonl"
    if events_path.is_file() and isinstance(entity, int):
        for line in events_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("kind") == "death" and event.get("playerId") == entity and int(event.get("t") or 0) > 0:
                deaths.append(int(event["t"]))
    return list(recorder.get("positionSamples") or []), deaths


def _previous(ctx, step_name: str) -> dict:
    for item in ctx.db.checkpoints(ctx.job_id):
        if item["step_name"] == step_name:
            return item["state"]
    raise UserFacingError(f"앞 단계({step_name})의 기록이 없습니다. 이어서 실행해 보세요.")
