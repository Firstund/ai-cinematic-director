"""Copy a .mcpr into the project and read metaData.json from the copy.

The original path is opened only through copy_readonly, which uses mode ``rb``.
Packet data, markers, and mods are not parsed in this phase.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

from cinematic_director.db import utcnow
from cinematic_director.errors import JobCancelled, UserFacingError
from cinematic_director.metadata import read_metadata_entry
from cinematic_director.replay_files import copy_readonly, normalize_entered_path, sha256_file


class _StatSource:
    name = "stat_source"
    label = "원본 확인"

    def run(self, ctx) -> dict:
        entered = normalize_entered_path(str(ctx.payload.get("source_path", "")))
        if not entered:
            raise UserFacingError("리플레이 파일 경로가 없습니다.")
        path = Path(entered)
        if not path.is_absolute():
            path = (Path.cwd() / path).resolve()
        else:
            path = path.resolve()
        if not path.exists():
            raise UserFacingError(f"파일을 찾지 못했습니다: {path}")
        if not path.is_file():
            raise UserFacingError("그 경로는 파일이 아닙니다.")
        if path.suffix.lower() != ".mcpr":
            raise UserFacingError("Replay Mod 파일(.mcpr)만 가져옵니다.")
        ctx.log("info", f"원본 경로를 확인했습니다. 이 파일은 읽기만 합니다: {path}")
        return {
            "entered_path": entered,
            "original_path": str(path),
            "original_filename": path.name,
            "size_bytes": path.stat().st_size,
        }


class _CopyAndHash:
    name = "copy_and_hash"
    label = "복사와 해시"

    def run(self, ctx) -> dict:
        previous = _previous(ctx, "stat_source")
        src = Path(previous["original_path"])
        replay_id = str(ctx.payload["replay_id"])
        dst = ctx.workspace / "replays" / f"{replay_id}.mcpr"
        try:
            dst.resolve().relative_to(ctx.workspace.resolve())
        except ValueError as exc:
            raise UserFacingError("복사본 경로가 프로젝트 폴더 밖입니다. 원본은 수정하지 않았습니다.") from exc
        ctx.log("info", "프로젝트 폴더에 복사본을 만듭니다. 원본 파일은 수정하지 않습니다.")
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
        return {
            "copy_path": str(dst),
            "sha256": digest,
            "size_bytes": dst.stat().st_size,
        }


class _ValidateZip:
    name = "validate_zip"
    label = "ZIP 검사"

    def run(self, ctx) -> dict:
        copy_path = Path(_previous(ctx, "copy_and_hash")["copy_path"])
        if not zipfile.is_zipfile(copy_path):
            ctx.log("error", "복사본이 ZIP 형식이 아닙니다. .mcpr 은 ZIP 이어야 합니다.")
            return {"zip_valid": False, "zip_entry_count": None, "metadata": None}
        with zipfile.ZipFile(copy_path, "r") as archive:
            count = len(archive.namelist())
            metadata = read_metadata_entry(archive)
        ctx.log("info", f"ZIP 으로 열렸습니다. 항목 {count}개. 패킷은 읽지 않습니다.")
        if metadata["metadata_present"] and not metadata["metadata_error"]:
            ctx.log("info", "metaData.json 을 읽었습니다.")
        elif metadata["metadata_present"] and metadata["metadata_error"]:
            ctx.log("error", metadata["metadata_error"])
        else:
            ctx.log("warning", "metaData.json 이 없습니다. 없는 것으로 기록합니다.")
        for warning in metadata["warnings"]:
            if warning != metadata["metadata_error"]:
                ctx.log("warning", warning)
        return {
            "zip_valid": True,
            "zip_entry_count": count,
            "metadata": metadata,
        }


class _SaveRecord:
    name = "save_record"
    label = "기록 저장"

    def run(self, ctx) -> dict:
        stat = _previous(ctx, "stat_source")
        copied = _previous(ctx, "copy_and_hash")
        checked = _previous(ctx, "validate_zip")
        metadata = checked.get("metadata") or {
            "metadata_present": False,
            "metadata": None,
            "metadata_error": None,
            "summary": {},
            "warnings": [],
            "uninterpreted_keys": [],
            "invalid_keys": [],
        }
        # Re-hash the copy we own. Do not touch the original again.
        copy_path = Path(copied["copy_path"])
        digest = sha256_file(copy_path)
        if digest != copied["sha256"]:
            raise UserFacingError("저장해 둔 복사본의 해시가 바뀌었습니다. 원본은 수정하지 않았습니다.")
        report = {
            "zip_valid": bool(checked["zip_valid"]),
            "zip_entry_count": checked.get("zip_entry_count"),
            "metadata_present": bool(metadata["metadata_present"]),
            "metadata": metadata["metadata"],
            "metadata_error": metadata["metadata_error"],
            "summary": metadata["summary"],
            "warnings": metadata["warnings"],
            "uninterpreted_keys": metadata["uninterpreted_keys"],
        }
        record = {
            "id": ctx.payload["replay_id"],
            "project_id": ctx.project_id,
            "job_id": ctx.job_id,
            "original_path": stat["original_path"],
            "entered_path": stat["entered_path"],
            "original_filename": stat["original_filename"],
            "copy_path": copied["copy_path"],
            "sha256": digest,
            "size_bytes": copy_path.stat().st_size,
            "imported_at": utcnow(),
            "report": report,
        }
        ctx.db.replay_upsert(record)
        saved = ctx.db.replay_get(record["id"])
        ctx.log("info", "복사본과 해시를 프로젝트에 기록했습니다.")
        if not report["zip_valid"]:
            raise UserFacingError("ZIP 파일이 아닙니다. 복사본은 프로젝트 안에 남겨 두었고, 원본은 수정하지 않았습니다.")
        if report["metadata_error"]:
            raise UserFacingError(report["metadata_error"] + " 원본은 수정하지 않았습니다.")
        return {"replay": saved}


class ReplayImportJob:
    job_type = "replay_import"
    label = "리플레이 가져오기"
    summary = "원본 .mcpr 을 복사하고, 복사본이 ZIP 인지와 metaData.json 이 있는지만 확인합니다."

    def steps(self, payload: dict) -> list:
        del payload
        return [_StatSource(), _CopyAndHash(), _ValidateZip(), _SaveRecord()]


def _previous(ctx, step_name: str) -> dict:
    for item in ctx.db.checkpoints(ctx.job_id):
        if item["step_name"] == step_name:
            return item["state"]
    raise UserFacingError(f"앞 단계({step_name})의 기록이 없습니다. 이어서 실행해 보세요.")
