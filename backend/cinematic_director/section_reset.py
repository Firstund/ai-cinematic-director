"""Clear every section for one replay and keep a JSON backup first.

The original .mcpr, the extraction folder, imported videos, and frame files
are not opened for writing. Only timeline rows, analysis rows, proposals, and
the per-section analysis cache under the project workspace are removed.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from cinematic_director.db import Database, utcnow
from cinematic_director.errors import UserFacingError

RESET_FORMAT = "ai-cinematic-director.section-reset"
RESET_VERSION = 1


def reset_sections(db: Database, project_id: str, replay_id: str) -> dict[str, Any]:
    from cinematic_director.timeline import ensure_default_section, timeline_document

    project, extraction = _require_context(db, project_id, replay_id)
    workspace = Path(project["workspace_dir"])
    sections = db.section_list(project_id, replay_id)
    analyses = db.scene_analysis_list(project_id, replay_id)
    proposals = db.proposal_list(project_id, replay_id)
    locked = sum(1 for row in sections if _is_locked(row))
    backup = _write_snapshot(workspace, replay_id, sections, analyses, proposals, locked)
    _clear_live(db, workspace, project_id, replay_id, [row["id"] for row in sections], clear_segment_cache=True)
    ensure_default_section(db, project_id, replay_id, extraction["summary"])
    return {
        "backupVersion": backup["version"],
        "backupPath": backup["path"],
        "deletedSections": len(sections),
        "deletedLocked": locked,
        "deletedAnalyses": len(analyses),
        "deletedProposals": len(proposals),
        "timeline": timeline_document(db, project_id, replay_id),
    }


def restore_sections(db: Database, project_id: str, replay_id: str, version: int | None = None) -> dict[str, Any]:
    from cinematic_director.timeline import timeline_document

    project, _extraction = _require_context(db, project_id, replay_id)
    workspace = Path(project["workspace_dir"])
    snapshot = _read_snapshot(workspace, replay_id, version)
    current_ids = [row["id"] for row in db.section_list(project_id, replay_id)]
    _clear_live(db, workspace, project_id, replay_id, current_ids)
    for section in snapshot.get("sections") or []:
        _insert_section(db, section)
    for analysis in snapshot.get("analyses") or []:
        db.scene_analysis_insert(analysis)
        _rewrite_analysis_file(workspace, analysis)
    for proposal in snapshot.get("proposals") or []:
        db.proposal_insert(proposal)
    return {
        "backupVersion": int(snapshot["backupVersion"]),
        "restoredSections": len(snapshot.get("sections") or []),
        "restoredLocked": int(snapshot.get("lockedCount") or 0),
        "restoredAnalyses": len(snapshot.get("analyses") or []),
        "restoredProposals": len(snapshot.get("proposals") or []),
        "timeline": timeline_document(db, project_id, replay_id),
    }


def list_resets(db: Database, project_id: str, replay_id: str) -> dict[str, Any]:
    project, _extraction = _require_context(db, project_id, replay_id)
    folder = _reset_dir(Path(project["workspace_dir"]), replay_id)
    backups = []
    if folder.is_dir():
        for path in sorted(folder.glob("v*.json")):
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if document.get("format") != RESET_FORMAT:
                continue
            backups.append(
                {
                    "version": int(document.get("backupVersion") or 0),
                    "createdAt": document.get("createdAt"),
                    "sectionCount": int(document.get("sectionCount") or 0),
                    "lockedCount": int(document.get("lockedCount") or 0),
                }
            )
    return {"replayId": replay_id, "backups": backups}


def _require_context(db: Database, project_id: str, replay_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    project = db.project_get(project_id)
    if project is None:
        raise UserFacingError("프로젝트를 찾지 못했습니다.", status_code=404, code="not_found")
    if db.replay_get(replay_id) is None or db.replay_get(replay_id)["project_id"] != project_id:
        raise UserFacingError("리플레이를 찾지 못했습니다.", status_code=404, code="not_found")
    extraction = db.extraction_latest(project_id, replay_id)
    if extraction is None:
        raise UserFacingError("아직 추출 결과가 없습니다. 먼저 플레이어와 사건을 추출하세요.", code="no_extraction")
    return project, extraction


def _write_snapshot(
    workspace: Path,
    replay_id: str,
    sections: list[dict[str, Any]],
    analyses: list[dict[str, Any]],
    proposals: list[dict[str, Any]],
    locked: int,
) -> dict[str, Any]:
    folder = _reset_dir(workspace, replay_id)
    folder.mkdir(parents=True, exist_ok=True)
    version = _next_version(folder)
    document = {
        "format": RESET_FORMAT,
        "formatVersion": RESET_VERSION,
        "notReplayModFormat": True,
        "note": "구간 초기화 전에 남긴 백업입니다. 원본 리플레이, 추출 데이터, 영상, 프레임은 들어 있지 않습니다.",
        "backupVersion": version,
        "createdAt": utcnow(),
        "replayId": replay_id,
        "sectionCount": len(sections),
        "lockedCount": locked,
        "sections": sections,
        "analyses": analyses,
        "proposals": proposals,
    }
    path = folder / f"v{version:03d}.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
    return {"version": version, "path": str(path)}


def _read_snapshot(workspace: Path, replay_id: str, version: int | None) -> dict[str, Any]:
    folder = _reset_dir(workspace, replay_id)
    if version is None:
        paths = sorted(folder.glob("v*.json")) if folder.is_dir() else []
        if not paths:
            raise UserFacingError("되돌릴 구간 백업이 없습니다.", status_code=404, code="not_found")
        path = paths[-1]
    else:
        path = folder / f"v{int(version):03d}.json"
        if not path.is_file():
            raise UserFacingError("그 버전의 구간 백업이 없습니다.", status_code=404, code="not_found")
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("format") != RESET_FORMAT:
        raise UserFacingError("구간 백업 형식이 아닙니다.")
    return document


def _clear_live(
    db: Database,
    workspace: Path,
    project_id: str,
    replay_id: str,
    section_ids: list[str],
    *,
    clear_segment_cache: bool = False,
) -> None:
    for section_id in section_ids:
        _remove_analysis_cache(workspace, section_id)
    if clear_segment_cache:
        _remove_analysis_cache(workspace, "_boundary_cache")
        _remove_analysis_cache(workspace, "_segment_cache")
    db.scene_analysis_delete_replay(project_id, replay_id)
    db.proposal_delete_replay(project_id, replay_id)
    db.section_delete_replay(project_id, replay_id)


def _remove_analysis_cache(workspace: Path, section_id: str) -> None:
    if not section_id or any(part in section_id for part in ("/", "\\", "..")):
        return
    folder = (workspace / "analysis" / section_id).resolve()
    root = (workspace / "analysis").resolve()
    try:
        folder.relative_to(root)
    except ValueError:
        return
    if folder.is_dir():
        shutil.rmtree(folder)


def _rewrite_analysis_file(workspace: Path, analysis: dict[str, Any]) -> None:
    section_id = str(analysis.get("section_id") or "")
    if not section_id or any(part in section_id for part in ("/", "\\", "..")):
        return
    folder = workspace / "analysis" / section_id
    folder.mkdir(parents=True, exist_ok=True)
    version = int(analysis.get("version") or 1)
    path = folder / f"v{version:03d}.json"
    path.write_text(json.dumps(analysis.get("document") or {}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _insert_section(db: Database, section: dict[str, Any]) -> None:
    db.section_insert(
        section["id"],
        section["project_id"],
        section["replay_id"],
        int(section["start_ms"]),
        int(section["end_ms"]),
        section["label"],
        section.get("lead_player_uuid"),
        kind=section.get("kind"),
        source=section.get("source") or "user",
        evidence=section.get("evidence"),
        confidence=section.get("confidence"),
        locked=1 if section.get("locked") else 0,
        lead_locked=1 if section.get("lead_locked") else 0,
    )


def _reset_dir(workspace: Path, replay_id: str) -> Path:
    if any(part in replay_id for part in ("/", "\\", "..")):
        raise UserFacingError("리플레이 id가 잘못되었습니다.")
    return workspace / "section-resets" / replay_id


def _next_version(folder: Path) -> int:
    highest = 0
    for path in folder.glob("v*.json"):
        digits = path.stem[1:]
        if digits.isdigit():
            highest = max(highest, int(digits))
    return highest + 1


def _is_locked(row: dict[str, Any]) -> bool:
    return bool(row.get("locked")) or row.get("source") == "user"
