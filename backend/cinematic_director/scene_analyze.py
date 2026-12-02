"""Per-section Qwen analysis: frames plus a compact game summary.

MP4 files are not sent. Phase 0 rejected them. Frames are JPEGs with a text
timestamp in front of each image. A long section is split into chunks that fit
the context budget (8 frames were about 970 tokens at context 8192).

An invalid response is sent again once, with the same input, then marked
failed. Nothing in the reply is rewritten to make it pass.
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from cinematic_director.analysis_schema import (
    ANALYSIS_SCHEMA_NAME,
    OBSERVATION_SCHEMA_NAME,
    SCHEMA_VERSION,
    parse_json_object,
    response_format,
    schema_digest,
    validate_schema,
)
from cinematic_director.boundary import build_proposal
from cinematic_director.db import Database, new_id, utcnow
from cinematic_director.errors import JobCancelled, UserFacingError
from cinematic_director.frame_manifest import read_manifest
from cinematic_director.lm_client import LmClient, frames_for_budget
from cinematic_director.segment_events import GameEvent, World, load_world
from cinematic_director.time_mapping import video_time_ms

PROMPT_VERSION = "phase3-v1"
FORMAT_NAME = "ai-cinematic-director.analysis"
SUMMARY_CHAR_BUDGET = 4500

SYSTEM_KO = (
    "당신은 마인크래프트 리플레이 분석 보조입니다. "
    "프레임과 게임 기록에서 확인한 것만 한국어로 적으세요. "
    "기록에 없는 플레이어, 몬스터, 아이템 획득, 대화를 만들지 마세요. "
    "모르면 unknown과 불확실함으로 적으세요. "
    "시각은 리플레이 밀리초 정수입니다."
)


def analyze_sections(
    db: Database,
    *,
    workspace: Path,
    project_id: str,
    replay_id: str,
    video_id: str | None,
    section_ids: list[str] | None,
    model: str,
    base_url: str,
    api_key: str | None,
    timeout_s: float,
    context_tokens: int,
    cancel: Callable[[], bool],
    progress: Callable[[int, int, str], None],
    log: Callable[[str, str], None],
) -> dict[str, Any]:
    extraction = db.extraction_latest(project_id, replay_id)
    if extraction is None:
        raise UserFacingError("아직 추출 결과가 없습니다. 먼저 플레이어와 사건을 추출하세요.", code="no_extraction")
    video, manifest, frames_dir, mapping = _video_inputs(db, project_id, replay_id, video_id)
    world = load_world(Path(extraction["output_dir"]))
    rows = db.section_list(project_id, replay_id)
    if section_ids:
        wanted = set(section_ids)
        rows = [row for row in rows if row["id"] in wanted]
        missing = wanted - {row["id"] for row in rows}
        if missing:
            raise UserFacingError("고른 구간 중 이 리플레이에 없는 것이 있습니다.")
    if not rows:
        raise UserFacingError("분석할 구간이 없습니다. 먼저 구간을 나누거나 만드세요.")
    rows.sort(key=lambda row: (int(row["start_ms"]), row["id"]))
    client = LmClient(base_url, api_key, model, timeout_s=timeout_s, cancel=cancel)
    results = []
    total = len(rows)
    for index, section in enumerate(rows, start=1):
        if cancel():
            raise JobCancelled()
        progress(index - 1, total, f"{section['label']} 분석 준비")
        outcome = _analyze_one(
            db,
            client,
            workspace=workspace,
            world=world,
            section=section,
            rows=db.section_list(project_id, replay_id),
            manifest=manifest,
            frames_dir=frames_dir,
            mapping=mapping,
            video_id=None if video is None else video["id"],
            model=model,
            context_tokens=context_tokens,
            project_id=project_id,
            replay_id=replay_id,
            log=log,
            cancel=cancel,
        )
        results.append(outcome)
        progress(index, total, f"{section['label']} {outcome['status']}")
    return {
        "model": model,
        "promptVersion": PROMPT_VERSION,
        "schemaVersion": SCHEMA_VERSION,
        "contextTokens": context_tokens,
        "videoId": None if video is None else video["id"],
        "sections": results,
    }


def _analyze_one(
    db: Database,
    client: LmClient,
    *,
    workspace: Path,
    world: World,
    section: dict[str, Any],
    rows: list[dict[str, Any]],
    manifest: dict[str, Any] | None,
    frames_dir: Path | None,
    mapping: dict[str, Any],
    video_id: str | None,
    model: str,
    context_tokens: int,
    project_id: str,
    replay_id: str,
    log: Callable[[str, str], None],
    cancel: Callable[[], bool],
) -> dict[str, Any]:
    summary = _summary_text(world, section, rows, db)
    frames = _frames_for_section(manifest, frames_dir, section, mapping)
    frame_count = frames_for_budget(context_tokens, len(summary))
    digest = _input_hash(
        model=model,
        section=section,
        summary=summary,
        frames=frames,
        mapping=mapping,
        context_tokens=context_tokens,
        frame_count=frame_count,
    )
    cached = db.scene_analysis_cached(section["id"], digest)
    if cached is not None:
        log("info", f"{section['label']}: 입력 해시가 같아 저장된 분석을 그대로 씁니다.")
        return {"id": section["id"], "status": "ok", "version": cached["version"], "cached": True, "analysisId": cached["id"]}
    if _locked_section(section):
        log("info", f"{section['label']}: 잠긴 구간입니다. 분석은 저장하지만 경계는 덮어쓰지 않습니다.")
    observations, omitted = _observe(
        client,
        workspace,
        section,
        summary,
        frames,
        frame_count,
        digest,
        context_tokens,
        world.duration_ms,
        log,
        cancel,
    )
    if observations is None:
        return _store_failure(
            db,
            workspace,
            project_id,
            replay_id,
            section,
            model,
            digest,
            omitted or "청크 관찰이 실패했습니다.",
            [],
            "",
        )
    prompt = _synthesis_prompt(section, summary, observations, omitted, world.duration_ms)
    parsed, raw, errors = _ask(client, prompt, ANALYSIS_SCHEMA_NAME, 1400, lambda doc: _semantic(doc, section, world))
    if parsed is None:
        log("warning", f"{section['label']}: 응답이 스키마나 시간 검사를 통과하지 못했습니다.")
        return _store_failure(db, workspace, project_id, replay_id, section, model, digest, "분석 응답이 검사를 통과하지 못했습니다.", errors, raw)
    document = _wrap(section, parsed, model, digest, observations, _warnings(parsed, world, section))
    record = _insert_document(db, workspace, project_id, replay_id, section, model, digest, document, status="ok", error=None)
    _store_proposal(db, project_id, replay_id, section, rows, world, record["id"], parsed)
    log("info", f"{section['label']}: 분석을 저장했습니다. 버전 {record['version']}.")
    return {"id": section["id"], "status": "ok", "version": record["version"], "cached": False, "analysisId": record["id"]}


def _observe(
    client: LmClient,
    workspace: Path,
    section: dict[str, Any],
    summary: str,
    frames: list[dict[str, Any]],
    frame_count: int,
    digest: str,
    context_tokens: int,
    duration_ms: int,
    log: Callable[[str, str], None],
    cancel: Callable[[], bool],
) -> tuple[list[dict[str, Any]] | None, str | None]:
    if not frames:
        return [], "이 구간에 해당하는 프레임이 없습니다. 게임 기록만 보고 분석합니다."
    chunks = [frames[index : index + frame_count] for index in range(0, len(frames), frame_count)]
    cache_path = workspace / "analysis" / section["id"] / f"chunks-{digest[:16]}.json"
    saved = _read_chunk_cache(cache_path, digest)
    observations: list[dict[str, Any]] = []
    for index, chunk in enumerate(chunks):
        if cancel():
            raise JobCancelled()
        if index < len(saved):
            observations.append(saved[index])
            continue
        log("info", f"{section['label']}: 프레임 {len(chunk)}장 관찰 ({index + 1}/{len(chunks)})")
        prompt_text = _observation_prompt(summary, chunk, index, len(chunks))
        messages = [{"role": "system", "content": SYSTEM_KO}, {"role": "user", "content": _parts(prompt_text, chunk)}]
        parsed, _raw, errors = _ask_messages(
            client,
            messages,
            OBSERVATION_SCHEMA_NAME,
            700,
            lambda doc: _observation_semantic(doc, duration_ms),
        )
        if parsed is None:
            return None, "청크 관찰 응답이 검사를 통과하지 못했습니다. " + "; ".join(errors[:4])
        observations.append(parsed)
        _write_chunk_cache(cache_path, digest, observations)
    fitted, dropped = _fit_observations(observations, context_tokens, summary)
    note = None
    if dropped:
        note = f"구간이 길어 관찰 {len(observations)}개 중 {len(fitted)}개만 종합에 넣었습니다."
    return fitted, note


def _ask(client: LmClient, prompt: str, schema_name: str, max_tokens: int, semantic) -> tuple[dict[str, Any] | None, str, list[str]]:
    messages = [{"role": "system", "content": SYSTEM_KO}, {"role": "user", "content": prompt}]
    return _ask_messages(client, messages, schema_name, max_tokens, semantic)


def _ask_messages(
    client: LmClient,
    messages: list[dict[str, Any]],
    schema_name: str,
    max_tokens: int,
    semantic,
) -> tuple[dict[str, Any] | None, str, list[str]]:
    last_raw = ""
    last_errors = ["응답이 없습니다."]
    for _attempt in range(2):
        raw = client.complete(
            messages,
            response_format=response_format(schema_name),
            temperature=0.2,
            max_tokens=max_tokens,
        )
        last_raw = raw
        parsed, parse_error = parse_json_object(raw)
        if parsed is None:
            last_errors = [parse_error or "JSON이 아닙니다."]
            continue
        schema_errors = validate_schema(schema_name, parsed)
        if schema_errors:
            last_errors = schema_errors
            continue
        semantic_errors = semantic(parsed)
        if semantic_errors:
            last_errors = semantic_errors
            continue
        return parsed, raw, []
    return None, last_raw, last_errors


def _semantic(document: dict[str, Any], section: dict[str, Any], world: World) -> list[str]:
    errors: list[str] = []
    start = int(document["start_ms"])
    end = int(document["end_ms"])
    if start >= end:
        errors.append("시작 시각이 끝보다 앞섭니다.")
    if start < 0 or end > world.duration_ms:
        errors.append("시각이 리플레이 길이 밖에 있습니다.")
    if end <= int(section["start_ms"]) or start >= int(section["end_ms"]):
        errors.append("분석한 시간 범위가 이 구간과 겹치지 않습니다.")
    lead = document.get("lead_player_uuid")
    known = {player.uuid for player in world.players if player.uuid}
    if lead is not None and lead not in known:
        errors.append("리드 플레이어가 이 리플레이의 플레이어 목록에 없습니다.")
    previous = None
    valid_lines = {event.line for event in world.events}
    for moment in document.get("key_moments") or []:
        stamp = int(moment["replay_ms"])
        if stamp < int(section["start_ms"]) or stamp > int(section["end_ms"]):
            errors.append(f"핵심 순간 {stamp}가 구간 밖에 있습니다.")
        if stamp < 0 or stamp > world.duration_ms:
            errors.append(f"핵심 순간 {stamp}가 리플레이 밖에 있습니다.")
        if previous is not None and stamp < previous:
            errors.append("핵심 순간이 시간 순이 아닙니다.")
        previous = stamp
        for ref in moment.get("evidence") or []:
            if isinstance(ref, str) and ref.startswith("events.jsonl:"):
                line = _line_number(ref)
                if line is None or line not in valid_lines:
                    errors.append(f"없는 사건 인용입니다: {ref}")
    for moment in document.get("cinematic_moments") or []:
        stamp = int(moment["replay_ms"])
        if stamp < 0 or stamp > world.duration_ms:
            errors.append(f"연출 순간 {stamp}가 리플레이 밖에 있습니다.")
    suggestion = document.get("boundary_suggestion") or {}
    if suggestion.get("action") == "split":
        at = suggestion.get("at_ms")
        if isinstance(at, int) and (at < 0 or at > world.duration_ms):
            errors.append("경계 제안 시각이 리플레이 밖에 있습니다.")
    return errors[:12]


def _observation_semantic(document: dict[str, Any], duration_ms: int) -> list[str]:
    errors = []
    for item in document.get("observations") or []:
        stamp = int(item.get("t_ms") or 0)
        if stamp < 0 or stamp > duration_ms:
            errors.append(f"관찰 시각 {stamp}가 리플레이 밖에 있습니다.")
    return errors[:8]


def _warnings(document: dict[str, Any], world: World, section: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    start, end = int(section["start_ms"]), int(section["end_ms"])
    deaths = [event for event in world.events if event.kind == "death" and start <= event.t < end]
    summary = document.get("summary_ko") or ""
    moments = document.get("key_moments") or []
    if deaths and not _mentions_time(deaths, moments, summary, "사망"):
        warnings.append("사망 사건이 있는데 분석이 그 시각을 핵심 순간으로 말하지 않았습니다. 빠뜨렸을 수 있습니다.")
    hits = [event for event in world.events if event.kind in {"damage_event", "hurt_animation"} and start <= event.t < end]
    if hits and document.get("event_type") not in {"combat", "chase", "flee"} and not _mentions_time(hits, moments, summary, "피격"):
        warnings.append("피격 기록이 있는데 분석의 사건 종류와 핵심 순간에 반영되지 않았을 수 있습니다.")
    if document.get("event_type") in {"pickup", "interaction"}:
        warnings.append("추출 데이터에는 아이템 획득이나 플레이어 상호작용을 확정하는 사건이 없습니다. 이 분류는 모델의 제안입니다.")
    return warnings


def _mentions_time(events: list[GameEvent], moments: list[dict[str, Any]], summary: str, word: str) -> bool:
    if word in summary:
        return True
    for event in events:
        if any(abs(int(moment.get("replay_ms") or 0) - event.t) <= 3000 for moment in moments):
            return True
    return False


def _summary_text(world: World, section: dict[str, Any], rows: list[dict[str, Any]], db: Database) -> str:
    start, end = int(section["start_ms"]), int(section["end_ms"])
    lead = next((player for player in world.players if player.uuid == section.get("lead_player_uuid")), None)
    lines = [
        f"구간 {section.get('label')} / {start}–{end} ms ({_clock(start)}–{_clock(end)})",
        f"규칙 종류: {section.get('kind') or '없음'} / 출처: {section.get('source') or '없음'} / 잠김: {bool(section.get('locked'))}",
    ]
    if lead is None:
        lines.append("리드 플레이어: 없음")
    else:
        moved = _moved(lead.samples, start, end)
        lines.append(
            f"리드: {lead.name or '이름 없음'} uuid={lead.uuid} entity={lead.entity_id} "
            f"역할={lead.role} 이동={moved:.1f}칸"
        )
    hits = [
        event
        for event in world.events
        if start <= event.t < end and event.kind in {"damage_event", "hurt_animation", "death", "block_change"}
    ]
    lines.append("게임 사건 (이 목록에 있는 events.jsonl 번호만 인용):")
    if not hits:
        lines.append("- 이 구간의 피격, 사망, 블록 변경은 없습니다.")
    for event in hits[:24]:
        lines.append(
            f"- events.jsonl:{event.line} t={event.t} kind={event.kind} "
            f"entity={event.entity_id} player={event.player_id} cause={event.cause_entity_id}"
        )
    if len(hits) > 24:
        lines.append(f"- 그 밖 {len(hits) - 24}건은 같은 종류의 기록이 더 있습니다. 번호를 지어내지 마세요.")
    lines.extend(_nearby_lines(world, start, end))
    lines.append("이전 구간: " + _neighbor_text(db, rows, section, -1))
    lines.append("다음 구간: " + _neighbor_text(db, rows, section, 1))
    text = "\n".join(lines)
    if len(text) > SUMMARY_CHAR_BUDGET:
        text = text[: SUMMARY_CHAR_BUDGET - 20] + "\n…(요약이 길어 여기서 잘랐습니다)"
    return text


def _nearby_lines(world: World, start: int, end: int) -> list[str]:
    lines = ["근처 엔티티:"]
    seen = 0
    for entity_id, samples in world.tracks.items():
        info = world.entities.get(entity_id)
        if info is None or not info.hostile:
            continue
        inside = [sample for sample in samples if start <= sample.t < end]
        if not inside:
            continue
        lines.append(
            f"- entity={entity_id} type={info.type_name or 'unnamed'} source={info.type_name_source} "
            f"samples={len(inside)} tracks.jsonl:{inside[0].line}"
        )
        seen += 1
        if seen >= 8:
            break
    if seen == 0:
        lines.append("- 이 구간에 위치가 잡힌 몬스터(바닐라 적대 또는 이름 없는 모드 엔티티)는 없습니다.")
    return lines


def _neighbor_text(db: Database, rows: list[dict[str, Any]], section: dict[str, Any], direction: int) -> str:
    ordered = sorted(rows, key=lambda row: (int(row["start_ms"]), row["id"]))
    index = next((pos for pos, row in enumerate(ordered) if row["id"] == section["id"]), None)
    if index is None:
        return "없음"
    other_index = index + direction
    if other_index < 0 or other_index >= len(ordered):
        return "없음"
    other = ordered[other_index]
    text = f"{other['label']} {other.get('kind') or ''} {other['start_ms']}–{other['end_ms']}ms"
    latest = db.scene_analysis_latest(other["id"])
    if latest and latest["status"] == "ok":
        summary = (latest["document"].get("summary_ko") or "")[:180]
        if summary:
            text += f" / 분석: {summary}"
    return text


def _frames_for_section(
    manifest: dict[str, Any] | None,
    frames_dir: Path | None,
    section: dict[str, Any],
    mapping: dict[str, Any],
) -> list[dict[str, Any]]:
    if not manifest or frames_dir is None:
        return []
    start, end = int(section["start_ms"]), int(section["end_ms"])
    chosen = []
    for frame in manifest.get("frames") or []:
        replay_ms = frame.get("replayTimeMs")
        if replay_ms is None:
            replay_ms = _mapped_replay(frame.get("videoTimeMs"), mapping)
        if replay_ms is None or not (start <= int(replay_ms) < end):
            continue
        path = frames_dir / str(frame.get("file") or "")
        if not path.is_file():
            continue
        chosen.append(
            {
                "file": frame.get("file"),
                "path": str(path),
                "videoTimeMs": frame.get("videoTimeMs"),
                "replayTimeMs": int(replay_ms),
                "size": path.stat().st_size,
            }
        )
    return chosen


def _parts(text: str, frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for frame in frames:
        stamp = (
            f"frame:{frame['file']} 영상 {_clock(int(frame['videoTimeMs']))} = "
            f"리플레이 {_clock(int(frame['replayTimeMs']))} (replay_ms {frame['replayTimeMs']})"
        )
        parts.append({"type": "text", "text": stamp})
        parts.append({"type": "image_url", "image_url": {"url": _data_url(Path(frame["path"]))}})
    return parts


def _observation_prompt(summary: str, frames: list[dict[str, Any]], index: int, total: int) -> str:
    return (
        f"청크 {index + 1}/{total}. 각 이미지 앞의 문장이 그 프레임의 시각입니다. "
        "이미지를 직접 본 것만 observations에 적으세요. 게임 기록과 다르면 불확실하다고 적으세요.\n\n"
        + summary
    )


def _synthesis_prompt(
    section: dict[str, Any],
    summary: str,
    observations: list[dict[str, Any]],
    omitted: str | None,
    duration_ms: int,
) -> str:
    extra = f"\n참고: {omitted}\n" if omitted else ""
    return (
        "아래 청크 관찰과 게임 기록을 한 구간 분석 JSON으로 합치세요. "
        "start_ms와 end_ms는 이 구간 안이거나, 경계를 제안하더라도 리플레이 길이 안에 있어야 합니다. "
        f"리플레이 길이는 {duration_ms} ms, 이 구간은 {section['start_ms']}–{section['end_ms']} ms 입니다. "
        "importance와 tension은 0에서 1이고, 각각의 이유를 적으세요. "
        "boundary_suggestion.action은 keep, split, merge_next, trim 중 하나입니다. "
        "근거가 약하면 keep으로 두세요. 잠긴 구간이라도 제안만 하고, 적용은 하지 않습니다. "
        "key_moments.evidence에는 게임 기록에 있는 events.jsonl:번호만 쓰세요.\n"
        f"{extra}\n게임 기록:\n{summary}\n\n청크 관찰:\n"
        + json.dumps(observations, ensure_ascii=False)
    )


def _fit_observations(
    observations: list[dict[str, Any]],
    context_tokens: int,
    summary: str,
) -> tuple[list[dict[str, Any]], bool]:
    kept = list(observations)
    dropped = False
    while len(kept) > 2 and not _fits(kept, summary, context_tokens):
        del kept[len(kept) // 2]
        dropped = True
    return kept, dropped


def _fits(observations: list[dict[str, Any]], summary: str, context_tokens: int) -> bool:
    chars = len(summary) + len(json.dumps(observations, ensure_ascii=False))
    return chars // 3 + 900 + 1400 < context_tokens


def _wrap(
    section: dict[str, Any],
    parsed: dict[str, Any],
    model: str,
    digest: str,
    observations: list[dict[str, Any]],
    warnings: list[str],
) -> dict[str, Any]:
    return {
        "format": FORMAT_NAME,
        "version": 1,
        "section_id": section["id"],
        "model": model,
        "prompt_version": PROMPT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "input_hash": digest,
        "status": "ok",
        "refined_range": {"start_ms": parsed["start_ms"], "end_ms": parsed["end_ms"]},
        "observations": observations,
        "code_warnings": warnings,
        **parsed,
    }


def _store_failure(
    db: Database,
    workspace: Path,
    project_id: str,
    replay_id: str,
    section: dict[str, Any],
    model: str,
    digest: str,
    message: str,
    errors: list[str],
    raw: str,
) -> dict[str, Any]:
    document = {
        "format": FORMAT_NAME,
        "version": 1,
        "section_id": section["id"],
        "model": model,
        "prompt_version": PROMPT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "input_hash": digest,
        "status": "failed",
        "validation_errors": errors,
        "raw_excerpt": raw[:4000],
        "attempts": 2,
    }
    record = _insert_document(db, workspace, project_id, replay_id, section, model, digest, document, status="failed", error=message)
    return {"id": section["id"], "status": "failed", "version": record["version"], "cached": False, "analysisId": record["id"], "error": message}


def _insert_document(
    db: Database,
    workspace: Path,
    project_id: str,
    replay_id: str,
    section: dict[str, Any],
    model: str,
    digest: str,
    document: dict[str, Any],
    *,
    status: str,
    error: str | None,
) -> dict[str, Any]:
    version = db.scene_analysis_next_version(section["id"])
    document["analysis_version"] = version
    document["created_at"] = utcnow()
    folder = workspace / "analysis" / section["id"]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"v{version:03d}.json"
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    record = {
        "id": new_id(),
        "project_id": project_id,
        "replay_id": replay_id,
        "section_id": section["id"],
        "version": version,
        "status": status,
        "model": model,
        "prompt_version": PROMPT_VERSION,
        "input_hash": digest,
        "document": document,
        "error": error,
        "created_at": document["created_at"],
    }
    db.scene_analysis_insert(record)
    return record


def _store_proposal(
    db: Database,
    project_id: str,
    replay_id: str,
    section: dict[str, Any],
    rows: list[dict[str, Any]],
    world: World,
    analysis_id: str,
    parsed: dict[str, Any],
) -> None:
    events = [
        {"t": event.t, "kind": event.kind}
        for event in world.events
        if event.kind in {"damage_event", "hurt_animation", "death", "block_change"}
    ]
    proposal = build_proposal(
        project_id=project_id,
        replay_id=replay_id,
        section=section,
        sections=rows,
        duration_ms=world.duration_ms,
        analysis_id=analysis_id,
        suggestion=parsed.get("boundary_suggestion") or {},
        refined_start=int(parsed["start_ms"]),
        refined_end=int(parsed["end_ms"]),
        events=events,
    )
    if proposal is None:
        return
    db.proposal_supersede_pending(section["id"])
    db.proposal_insert(proposal)


def _input_hash(**parts: Any) -> str:
    blob = json.dumps(
        {
            "prompt": PROMPT_VERSION,
            "schema": schema_digest(),
            **parts,
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _video_inputs(db: Database, project_id: str, replay_id: str, video_id: str | None):
    videos = db.video_list(project_id)
    if video_id:
        video = next((item for item in videos if item["id"] == video_id), None)
        if video is None:
            raise UserFacingError("고른 영상이 이 프로젝트에 없습니다.", status_code=404, code="not_found")
    else:
        linked = [item for item in videos if item.get("replay_id") in {None, replay_id}]
        video = linked[0] if linked else None
    if video is None:
        raise UserFacingError("분석할 MP4가 없습니다. 먼저 분석 영상을 가져오고 프레임을 뽑으세요.")
    frame_set = db.frame_set_latest(project_id, video["id"])
    if frame_set is None:
        raise UserFacingError("프레임이 아직 없습니다. 프레임 뽑기를 먼저 실행하세요.")
    manifest = read_manifest(Path(frame_set["manifest_path"]))
    if not manifest or not manifest.get("frames"):
        raise UserFacingError("프레임 목록이 비어 있습니다. 프레임 뽑기를 다시 실행하세요.")
    frames_dir = Path(frame_set["manifest_path"]).parent
    mapping = db.mapping_get(video["id"]) or {"offsetMs": 0, "speed": 1}
    return video, manifest, frames_dir, mapping


def _read_chunk_cache(path: Path, digest: str) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    if saved.get("inputHash") != digest:
        return []
    chunks = saved.get("observations")
    return chunks if isinstance(chunks, list) else []


def _write_chunk_cache(path: Path, digest: str, observations: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"inputHash": digest, "observations": observations}, ensure_ascii=False),
        encoding="utf-8",
    )


def _data_url(path: Path) -> str:
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def _mapped_replay(video_ms: Any, mapping: dict[str, Any]) -> int | None:
    if video_ms is None:
        return None
    from cinematic_director.time_mapping import replay_time_ms

    return replay_time_ms(float(video_ms), float(mapping.get("offsetMs") or 0), float(mapping.get("speed") or 1))


def _moved(samples, start: int, end: int) -> float:
    from cinematic_director.segment_events import _distance

    total = 0.0
    previous = None
    for sample in samples:
        if not (start <= sample.t < end):
            continue
        if previous is not None:
            total += _distance(previous, sample)
        previous = sample
    return total


def _clock(ms: int) -> str:
    ms = max(0, int(ms))
    seconds, milli = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{milli:03d}"


def _line_number(ref: str) -> int | None:
    try:
        return int(ref.split(":", 1)[1])
    except (IndexError, ValueError):
        return None


def _locked_section(section: dict[str, Any]) -> bool:
    return bool(section.get("locked")) or section.get("source") == "user"


def present_analysis(db: Database, row: dict[str, Any], mapping: dict[str, Any] | None) -> dict[str, Any]:
    document = dict(row["document"])
    moments = []
    for moment in document.get("key_moments") or []:
        item = dict(moment)
        if mapping is not None:
            try:
                item["videoTimeMs"] = video_time_ms(
                    int(moment["replay_ms"]),
                    float(mapping.get("offsetMs") or 0),
                    float(mapping.get("speed") or 1),
                )
            except UserFacingError:
                item["videoTimeMs"] = None
        moments.append(item)
    document["key_moments"] = moments
    return {
        "id": row["id"],
        "sectionId": row["section_id"],
        "version": row["version"],
        "status": row["status"],
        "model": row["model"],
        "promptVersion": row["prompt_version"],
        "inputHash": row["input_hash"],
        "createdAt": row["created_at"],
        "error": row["error"],
        "document": document,
    }


def frame_set_dir_mapping(db: Database, project_id: str, replay_id: str) -> dict[str, Any] | None:
    videos = [item for item in db.video_list(project_id) if item.get("replay_id") in {None, replay_id}]
    if not videos:
        return None
    return db.mapping_get(videos[0]["id"]) or {"offsetMs": 0, "speed": 1}
