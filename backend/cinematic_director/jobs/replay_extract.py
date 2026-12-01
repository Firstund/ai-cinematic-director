"""Extract players, tracks, and verified events from the project copy.

Steps are safe to run again. A finished extract is cached by the copy's sha256,
so a retry does not read the packets a second time.
"""

from __future__ import annotations

from pathlib import Path

from cinematic_director.errors import UserFacingError
from cinematic_director.extract_run import EXTRACTOR_VERSION, run_extractor
from cinematic_director.replay_files import sha256_file
from cinematic_director.timeline import ensure_default_section, summary_from_output


class _ResolveCopy:
    name = "resolve_copy"
    label = "복사본 확인"

    def run(self, ctx) -> dict:
        replay_id = ctx.payload.get("replay_id")
        replays = ctx.db.replay_list(ctx.project_id)
        if replay_id:
            replay = next((item for item in replays if item["id"] == replay_id), None)
            if replay is None:
                raise UserFacingError("그 리플레이 복사본이 이 프로젝트에 없습니다.")
        elif len(replays) == 1:
            replay = replays[0]
        elif not replays:
            raise UserFacingError("먼저 리플레이 파일을 가져와 주세요.")
        else:
            raise UserFacingError("리플레이가 여러 개입니다. 어느 파일인지 지정해 주세요.")
        if not replay.get("zip_valid"):
            raise UserFacingError("복사본이 ZIP이 아니라 패킷을 읽지 않습니다. 원본은 수정하지 않았습니다.")
        copy = Path(replay["copy_path"]).resolve()
        workspace = ctx.workspace.resolve()
        try:
            copy.relative_to(workspace)
        except ValueError as exc:
            raise UserFacingError("복사본이 프로젝트 폴더 밖에 있습니다. 원본은 열지 않았습니다.") from exc
        original = Path(replay["original_path"]).resolve()
        if copy == original:
            raise UserFacingError("복사본 경로가 원본과 같습니다. 원본은 열지 않았습니다.")
        digest = sha256_file(copy)
        if digest != replay["sha256"]:
            raise UserFacingError("복사본 해시가 가져올 때와 다릅니다. 원본은 열지 않았습니다.")
        ctx.log("info", f"복사본을 확인했습니다. sha256={digest}")
        return {
            "replay_id": replay["id"],
            "copy_path": str(copy),
            "sha256": digest,
            "ignore_cache": bool(ctx.payload.get("ignore_cache")),
        }


class _RunExtract:
    name = "run_extract"
    label = "ReplayStudio 추출"

    def run(self, ctx) -> dict:
        previous = _previous(ctx, "resolve_copy")
        result = run_extractor(
            ctx,
            Path(previous["copy_path"]),
            previous["sha256"],
            ctx.workspace,
            ignore_cache=bool(previous.get("ignore_cache")),
        )
        result["replay_id"] = previous["replay_id"]
        return result


class _SaveIndex:
    name = "save_index"
    label = "플레이어와 구간 저장"

    def run(self, ctx) -> dict:
        previous = _previous(ctx, "run_extract")
        summary = summary_from_output(previous["output_dir"])
        if summary.get("inputSha256") != previous["sha256"]:
            raise UserFacingError("저장한 추출 결과가 다른 파일을 가리킵니다.")
        from cinematic_director.db import new_id

        ctx.db.extraction_insert(
            new_id(),
            ctx.project_id,
            previous["replay_id"],
            ctx.job_id,
            previous["sha256"],
            EXTRACTOR_VERSION,
            previous["output_dir"],
            summary,
        )
        ensure_default_section(ctx.db, ctx.project_id, previous["replay_id"], summary)
        recorder = summary.get("recorder") or {}
        name = recorder.get("name") or "알 수 없음"
        entity = recorder.get("entityId")
        ctx.log("info", f"녹화한 플레이어는 {name}, 엔티티 {entity} 입니다.")
        ctx.detail("플레이어 목록과 기본 구간을 저장했습니다.")
        return {
            "replay_id": previous["replay_id"],
            "sha256": previous["sha256"],
            "cached": bool(previous.get("cached")),
            "playerCount": len(summary.get("players") or []),
            "recorderName": recorder.get("name"),
            "recorderEntityId": entity,
            "packetsAtT0": (summary.get("timeModel") or {}).get("packetsAtT0"),
            "packetsAfterT0": (summary.get("timeModel") or {}).get("packetsAfterT0"),
        }


class ReplayExtractJob:
    job_type = "replaystudio_extract"
    label = "ReplayStudio 추출"
    summary = (
        "프로젝트 복사본을 ReplayStudio로 읽어 플레이어, 엔티티 위치, "
        "체력과 사망, 피격과 애니메이션, 소리, 블록 변경을 JSON으로 저장합니다. "
        "원본 .mcpr 은 열지 않습니다."
    )

    def steps(self, payload: dict) -> list:
        del payload
        return [_ResolveCopy(), _RunExtract(), _SaveIndex()]


def _previous(ctx, step_name: str) -> dict:
    for item in ctx.db.checkpoints(ctx.job_id):
        if item["step_name"] == step_name:
            return item["state"]
    raise UserFacingError(f"앞 단계({step_name})의 기록이 없습니다. 이어서 실행해 보세요.")
