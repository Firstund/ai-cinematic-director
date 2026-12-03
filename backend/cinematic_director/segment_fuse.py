"""Fuse event boundaries with visual-change boundaries, then ask the VLM only where they disagree.

Event detection stays the rule pass in segment_events. Its cuts are candidates
with scores, not the final timeline. Visual candidates come from frame
histograms. Ambiguous cuts can be confirmed by Qwen3-VL, eight frames at a time,
which fits the measured 8192 context. A failed or missing model keeps the fused cut.
Locked sections are applied later and are not rewritten.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from cinematic_director.db import new_id
from cinematic_director.analysis_schema import (
    parse_json_object,
    response_format,
    validate_schema,
)
from cinematic_director.errors import JobCancelled, UserFacingError
from cinematic_director.lm_client import LmClient, frames_for_budget
from cinematic_director.scene_analyze import SYSTEM_KO, _data_url
from cinematic_director.segment_events import (
    KIND_LABEL,
    RULE_KINDS,
    _clip_to_free,
    _describe,
    _row_locked,
    _unique_label,
    load_world,
    segment_world,
)
from cinematic_director.visual_bounds import score_frames, visual_candidates

BOUNDARY_SCHEMA = "boundary_judgement"
PROMPT_VERSION = "phase3-boundary-v1"
MAX_VLM = 16
KEEP_SCORE = 0.45

NOTICE_EVENTS = "분석 영상이 없어 게임 기록만으로 구간을 나눴습니다. 영상을 넣고 프레임을 뽑으면 화면 변화도 같이 봅니다."
NOTICE_NO_VLM = "LM Studio에 연결하지 못해, 게임 기록과 화면 변화만 합쳐 구간을 나눴습니다. 이 판단은 잠정입니다."
NOTICE_AI_OFF = "AI 경계 확인이 꺼져 있어, 게임 기록과 화면 변화만 합쳐 구간을 나눴습니다. 이 판단은 잠정입니다."
NOTICE_AGREE = "게임 기록과 화면 변화를 합쳤습니다. 애매한 경계가 없어 모델 확인은 건너뛰었습니다."
NOTICE_AI = "게임 기록과 화면 변화를 합친 뒤, 애매한 경계만 모델에 확인했습니다. 모델이 틀린 문장을 고치지는 않습니다."
NOTICE_AI_PARTIAL = "애매한 경계가 많아 일부만 모델에 확인했습니다. 나머지는 합친 점수로 남겼습니다."


def segment_settings_from_db(db) -> dict[str, Any]:
    return {
        "event_weight": _bounded_float(db.setting_get("segment_event_weight"), 1.0, 0.0, 5.0),
        "visual_weight": _bounded_float(db.setting_get("segment_visual_weight"), 1.0, 0.0, 5.0),
        "min_ms": int(_bounded_float(db.setting_get("segment_min_ms"), 3000, 1000, 60_000)),
        "max_ms": 90_000,
        "tolerance_ms": int(_bounded_float(db.setting_get("segment_tolerance_ms"), 2000, 200, 10_000)),
        "use_ai": (db.setting_get("segment_use_ai") or "1") not in {"0", "false", "no"},
    }


def event_candidates(segments: list[dict[str, Any]], deaths_ms: list[int]) -> list[dict[str, Any]]:
    scores = {
        "combat": 0.95,
        "chase": 0.8,
        "flee": 0.8,
        "encounter": 0.7,
        "build": 0.65,
        "explore": 0.4,
        "rest": 0.45,
        "unknown": 0.35,
    }
    found: list[dict[str, Any]] = []
    for segment in segments:
        start = int(segment["start_ms"])
        if start <= 0:
            continue
        kind = segment.get("kind") or "unknown"
        found.append(
            {
                "t_ms": start,
                "score": scores.get(kind, 0.4),
                "source": "event",
                "kind": kind,
                "hard": False,
                "reason": f"게임 기록에서 {KIND_LABEL.get(kind, kind)} 구간이 시작됩니다.",
            }
        )
    for moment in deaths_ms:
        found.append(
            {
                "t_ms": int(moment),
                "score": 1.0,
                "source": "event",
                "kind": "combat",
                "hard": True,
                "reason": "사망 기록이 있어 여기서 구간을 나눕니다.",
            }
        )
    return found


def fuse_candidates(
    duration_ms: int,
    events: list[dict[str, Any]],
    visuals: list[dict[str, Any]],
    rule_segments: list[dict[str, Any]],
    *,
    event_weight: float,
    visual_weight: float,
    tolerance_ms: int,
    min_ms: int,
    max_ms: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    clusters = _cluster(events + visuals, tolerance_ms, event_weight, visual_weight)
    kept = [item for item in clusters if item["hard"] or item["score"] >= KEEP_SCORE]
    cuts = sorted({0, duration_ms, *(int(item["t_ms"]) for item in kept if 0 < int(item["t_ms"]) < duration_ms)})
    segments = _segments_from_cuts(cuts, duration_ms, kept, rule_segments, min_ms, max_ms)
    ambiguous = [item for item in kept if _is_ambiguous(item)]
    return segments, ambiguous


def judge_boundary(
    client: LmClient,
    boundary: dict[str, Any],
    frames: list[dict[str, Any]],
    summary: str,
    duration_ms: int,
) -> dict[str, Any] | None:
    """Return a valid judgement, or None after one retry. None means keep the fused cut."""
    prompt = (
        "아래 프레임은 경계 시각 앞과 뒤입니다. 각 이미지 앞의 문장이 리플레이 시각입니다.\n"
        "게임 기록과 화면을 보고, 이 시각이 진짜 장면 경계인지 JSON으로만 답하세요. "
        "기록이나 화면에 변화가 없으면 is_boundary는 false입니다. 없는 사건을 만들지 마세요.\n"
        f"경계 후보: {boundary['t_ms']}ms. 이유 후보: {boundary.get('reason')}\n"
        f"리플레이 길이: {duration_ms}ms\n{summary}"
    )
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for frame in frames[:8]:
        content.append(
            {
                "type": "text",
                "text": f"replay_ms {int(frame['replayTimeMs'])} frame:{frame.get('file')}",
            }
        )
        content.append({"type": "image_url", "image_url": {"url": _data_url(Path(frame["path"]))}})
    messages = [{"role": "system", "content": SYSTEM_KO}, {"role": "user", "content": content}]
    last_errors: list[str] = []
    for _attempt in range(2):
        raw = client.complete(
            messages,
            response_format=response_format(BOUNDARY_SCHEMA),
            temperature=0.2,
            max_tokens=400,
        )
        parsed, error = parse_json_object(raw)
        if parsed is None:
            last_errors = [error or "JSON이 아닙니다."]
            continue
        schema_errors = validate_schema(BOUNDARY_SCHEMA, parsed)
        if schema_errors:
            last_errors = schema_errors
            continue
        if parsed["label"] not in RULE_KINDS and parsed["label"] not in {"interaction", "pickup", "unknown"}:
            last_errors = ["라벨이 목록에 없습니다."]
            continue
        return parsed
    boundary["fallback"] = "; ".join(last_errors[:3])
    return None


def apply_fused_sections(
    db,
    project_id: str,
    replay_id: str,
    pieces: list[dict[str, Any]],
    source: str,
    duration_ms: int,
) -> dict[str, Any]:
    from cinematic_director.timeline import timeline_document

    rows = db.section_list(project_id, replay_id)
    locked = [row for row in rows if _row_locked(row)]
    unlocked = [row for row in rows if not _row_locked(row)]
    clipped = _clip_to_free(pieces, locked, duration_ms)
    world = load_world(Path(db.extraction_latest(project_id, replay_id)["output_dir"]))
    described = []
    for item in clipped:
        piece = _describe(world, item["start_ms"], item["end_ms"], item["kind"], 0)
        evidence = piece["evidence"]
        evidence["fusionNotice"] = item.get("fusionNotice")
        evidence["boundaries"] = item.get("boundaries") or []
        evidence["fusion"] = item.get("fusion")
        piece["evidence"] = evidence
        piece["kind"] = item["kind"]
        piece["label"] = KIND_LABEL.get(item["kind"], piece["label"])
        described.append(piece)
    for row in unlocked:
        db.proposal_supersede_pending(row["id"])
        db.section_delete(row["id"])
    used = {row["label"] for row in locked}
    for piece in described:
        label = _unique_label(piece["label"], used)
        used.add(label)
        db.section_insert(
            new_id(),
            project_id,
            replay_id,
            piece["start_ms"],
            piece["end_ms"],
            label,
            piece["lead_player_uuid"],
            kind=piece["kind"],
            source=source,
            evidence=piece["evidence"],
            confidence="provisional",
            locked=0,
            lead_locked=0,
        )
    return timeline_document(db, project_id, replay_id)


def run_fused_segmentation(
    db,
    *,
    workspace: Path,
    project_id: str,
    replay_id: str,
    settings: dict[str, Any],
    ffmpeg: str | None,
    lm_ready: dict[str, Any] | None,
    cancel: Callable[[], bool],
    progress: Callable[[int, int, str], None],
    log: Callable[[str, str], None],
) -> dict[str, Any]:
    extraction = db.extraction_latest(project_id, replay_id)
    if extraction is None:
        raise UserFacingError("아직 추출 결과가 없습니다. 먼저 플레이어와 사건을 추출하세요.", code="no_extraction")
    world = load_world(Path(extraction["output_dir"]))
    frames = _load_frames(db, project_id, replay_id)
    sha = (extraction.get("summary") or {}).get("inputSha256")
    from cinematic_director.event_refine import extra_candidates, load_current, overlay_world, run_event_refinement

    refined = load_current(workspace, replay_id, sha)
    if frames and refined is None:
        log("info", "다듬은 사건이 없어, 구간을 나누기 전에 영상과 함께 사건을 다듬습니다.")
        progress(1, 5, "영상과 함께 사건을 먼저 다듬습니다.")
        run_event_refinement(
            workspace=workspace,
            extraction_dir=Path(extraction["output_dir"]),
            extraction_sha=sha,
            replay_id=replay_id,
            frames=frames,
            ffmpeg=ffmpeg,
            tolerance_ms=int(settings["tolerance_ms"]),
            use_ai=bool(settings["use_ai"]),
            lm_ready=lm_ready,
            cancel=cancel,
            progress=progress,
            log=log,
        )
        refined = load_current(workspace, replay_id, sha)
    if refined:
        world = overlay_world(world, refined)
        log("info", "구간 나누기는 다듬은 사건을 사용합니다. 원본 events.jsonl 은 바꾸지 않았습니다.")
    progress(1, 5, "게임 기록에서 경계 후보를 모읍니다.")
    rule_segments = segment_world(world)
    deaths = [((event.t // 1000) + 1) * 1000 for event in world.events if event.kind == "death" and event.t > 0]
    events = event_candidates(rule_segments, deaths)
    events.extend(extra_candidates(refined))
    notice = NOTICE_EVENTS
    fusion_name = "events-only"
    visuals: list[dict[str, Any]] = []
    if frames:
        progress(2, 5, "뽑힌 프레임의 색 변화를 계산합니다.")
        scored = score_frames(frames, ffmpeg)
        if scored:
            visuals = visual_candidates(scored)
            notice = NOTICE_AGREE
            fusion_name = "event+visual"
        else:
            notice = "프레임은 있지만 화면 변화를 계산하지 못했습니다. 게임 기록만으로 나눴습니다."
    else:
        progress(2, 5, "분석 프레임이 없어 화면 변화는 건너뜁니다.")
    progress(3, 5, "게임 기록과 화면 변화를 한 시간축에 합칩니다.")
    segments, ambiguous = fuse_candidates(
        world.duration_ms,
        events,
        visuals,
        rule_segments,
        event_weight=float(settings["event_weight"]),
        visual_weight=float(settings["visual_weight"]),
        tolerance_ms=int(settings["tolerance_ms"]),
        min_ms=int(settings["min_ms"]),
        max_ms=int(settings["max_ms"]),
    )
    use_ai = bool(settings["use_ai"]) and lm_ready is not None and bool(frames) and bool(visuals)
    if settings["use_ai"] and lm_ready is None and visuals:
        notice = NOTICE_NO_VLM
        log("info", "LM Studio를 쓸 수 없어 모델 확인 없이 합친 경계를 저장합니다.")
    elif not settings["use_ai"] and visuals:
        notice = NOTICE_AI_OFF
        log("info", "AI 경계 확인이 꺼져 있어 합친 점수로 구간을 만듭니다.")
    if use_ai and ambiguous:
        notice = NOTICE_AI
        chosen = ambiguous[:MAX_VLM]
        if len(ambiguous) > MAX_VLM:
            notice = NOTICE_AI_PARTIAL
            log("info", f"애매한 경계 {len(ambiguous)}개 중 {MAX_VLM}개만 모델에 확인합니다.")
        cache_path = workspace / "analysis" / "_boundary_cache" / "judgements.json"
        cache = _read_cache(cache_path)
        client = LmClient(
            lm_ready["base_url"],
            lm_ready["api_key"],
            lm_ready["model"],
            timeout_s=180,
            cancel=cancel,
        )
        for index, boundary in enumerate(chosen, start=1):
            if cancel():
                raise JobCancelled()
            progress(3, 5, f"애매한 경계 {index}/{len(chosen)}를 모델에 확인합니다.")
            nearby = _frames_around(frames, int(boundary["t_ms"]))
            summary = _boundary_summary(world, int(boundary["t_ms"]))
            key = _cache_key(boundary, nearby, summary, lm_ready["model"])
            judgement = cache.get(key)
            if judgement is None and key not in cache:
                try:
                    judgement = judge_boundary(client, boundary, nearby, summary, world.duration_ms)
                except JobCancelled:
                    raise
                except UserFacingError as exc:
                    log("warning", exc.message)
                    judgement = None
                cache[key] = judgement
                _write_cache(cache_path, cache)
            _apply_one_judgement(boundary, judgement)
        _drop_rejected(segments, chosen)
        _refresh_boundaries(segments, chosen)
    elif use_ai:
        log("info", "애매한 경계가 없어 모델 확인은 건너뜁니다.")
    for segment in segments:
        segment["fusionNotice"] = notice
        segment["fusion"] = fusion_name if not use_ai else "event+visual+ai"
    progress(4, 5, "잠기지 않은 구간만 저장합니다.")
    source = "rule" if fusion_name == "events-only" else "fused"
    document = apply_fused_sections(db, project_id, replay_id, segments, source, world.duration_ms)
    log("info", notice)
    return {"notice": notice, "fusion": fusion_name if not use_ai else "event+visual+ai", "sections": len(document["sections"])}


def _cluster(
    candidates: list[dict[str, Any]],
    tolerance_ms: int,
    event_weight: float,
    visual_weight: float,
) -> list[dict[str, Any]]:
    ordered = sorted(candidates, key=lambda item: int(item["t_ms"]))
    groups: list[list[dict[str, Any]]] = []
    for item in ordered:
        if not groups or int(item["t_ms"]) - int(groups[-1][0]["t_ms"]) > tolerance_ms:
            groups.append([item])
        else:
            groups[-1].append(item)
    weight_sum = event_weight + visual_weight or 1.0
    clusters = []
    for group in groups:
        event_score = max((float(item["score"]) for item in group if item["source"] == "event"), default=0.0)
        visual_score = max((float(item["score"]) for item in group if item["source"] == "visual"), default=0.0)
        if event_score and visual_score:
            score = (event_weight * event_score + visual_weight * visual_score) / weight_sum
            score = min(1.0, score + 0.1)
        else:
            score = event_score or visual_score
        sources = sorted({item["source"] for item in group})
        kind = next((item.get("kind") for item in group if item.get("hard") and item.get("kind")), None)
        if kind is None:
            kind = next((item.get("kind") for item in sorted(group, key=lambda entry: -float(entry["score"])) if item.get("kind")), None)
        hard = any(item.get("hard") for item in group)
        moment = int(round(sum(int(item["t_ms"]) for item in group) / len(group)))
        if hard:
            moment = int(next(item["t_ms"] for item in group if item.get("hard")))
        clusters.append(
            {
                "t_ms": moment,
                "score": round(score, 3),
                "sources": sources,
                "kind": kind,
                "hard": hard,
                "reason": " ".join(item["reason"] for item in group[:2]),
                "event_score": event_score,
                "visual_score": visual_score,
                "rejected": False,
            }
        )
    return clusters


def _is_ambiguous(cluster: dict[str, Any]) -> bool:
    if cluster.get("hard"):
        return False
    sources = set(cluster.get("sources") or [])
    if sources == {"event", "visual"} and abs(float(cluster["event_score"]) - float(cluster["visual_score"])) < 0.25:
        return False
    if sources == {"event", "visual"}:
        return True
    return 0.35 <= float(cluster["score"]) < 0.8


def _segments_from_cuts(
    cuts: list[int],
    duration_ms: int,
    clusters: list[dict[str, Any]],
    rule_segments: list[dict[str, Any]],
    min_ms: int,
    max_ms: int,
) -> list[dict[str, Any]]:
    spans = [(start, end) for start, end in zip(cuts, cuts[1:]) if end > start]
    segments = []
    for start, end in spans:
        opening = next((item for item in clusters if abs(int(item["t_ms"]) - start) <= 1), None)
        kind = _kind_for(start, end, opening, rule_segments)
        segments.append(
            {
                "start_ms": start,
                "end_ms": end,
                "kind": kind,
                "boundaries": [] if opening is None else [_public_boundary(opening)],
                "hard_start": bool(opening and opening.get("hard")),
                "hard_end": any(item.get("hard") and abs(int(item["t_ms"]) - end) <= 1 for item in clusters),
            }
        )
    merged: list[dict[str, Any]] = []
    for segment in segments:
        if (
            merged
            and segment["end_ms"] - segment["start_ms"] < min_ms
            and not segment["hard_start"]
            and not merged[-1]["hard_end"]
        ):
            merged[-1]["end_ms"] = segment["end_ms"]
            merged[-1]["hard_end"] = segment["hard_end"]
            continue
        if merged and merged[-1]["end_ms"] - merged[-1]["start_ms"] < min_ms and not segment["hard_start"] and not merged[-1]["hard_end"]:
            segment["start_ms"] = merged[-1]["start_ms"]
            segment["boundaries"] = merged[-1]["boundaries"] + segment["boundaries"]
            segment["hard_start"] = merged[-1]["hard_start"]
            merged[-1] = segment
            continue
        merged.append(segment)
    output: list[dict[str, Any]] = []
    for segment in merged:
        length = segment["end_ms"] - segment["start_ms"]
        if length <= max_ms or segment["hard_end"]:
            output.append(segment)
            continue
        cursor = segment["start_ms"]
        while segment["end_ms"] - cursor > max_ms:
            output.append({**segment, "start_ms": cursor, "end_ms": cursor + max_ms, "boundaries": segment["boundaries"] if cursor == segment["start_ms"] else []})
            cursor += max_ms
        output.append({**segment, "start_ms": cursor, "boundaries": []})
    return output


def _refresh_boundaries(segments: list[dict[str, Any]], judged: list[dict[str, Any]]) -> None:
    for segment in segments:
        opening = next(
            (
                item
                for item in judged
                if not item.get("rejected") and abs(int(item["t_ms"]) - int(segment["start_ms"])) <= 1
            ),
            None,
        )
        if opening is not None:
            segment["boundaries"] = [_public_boundary(opening)]


def _kind_for(start: int, end: int, opening: dict[str, Any] | None, rule_segments: list[dict[str, Any]]) -> str:
    best_overlap = 0
    best_kind = None
    for segment in rule_segments:
        overlap = min(end, int(segment["end_ms"])) - max(start, int(segment["start_ms"]))
        if overlap > best_overlap:
            best_overlap = overlap
            best_kind = segment.get("kind")
    if best_kind:
        return best_kind
    if opening and opening.get("kind") in RULE_KINDS:
        return opening["kind"]
    return "explore"


def _public_boundary(cluster: dict[str, Any]) -> dict[str, Any]:
    sources = list(cluster.get("sources") or [])
    if cluster.get("ai"):
        sources.append("ai")
    return {
        "replay_ms": int(cluster["t_ms"]),
        "sources": sources,
        "score": cluster.get("score"),
        "reason": cluster.get("reason"),
        "fallback": cluster.get("fallback"),
    }


def _apply_one_judgement(boundary: dict[str, Any], judgement: dict[str, Any] | None) -> None:
    if judgement is None:
        if not boundary.get("fallback"):
            boundary["fallback"] = "모델 응답이 없어 합친 점수를 유지했습니다."
        return
    if not judgement.get("is_boundary"):
        boundary["reason"] = judgement.get("reason") or boundary.get("reason")
        if boundary.get("hard"):
            return
        boundary["rejected"] = True
        return
    boundary["ai"] = True
    boundary["reason"] = judgement.get("reason") or boundary.get("reason")
    if judgement.get("label") in RULE_KINDS:
        boundary["kind"] = judgement["label"]


def _drop_rejected(segments: list[dict[str, Any]], judged: list[dict[str, Any]]) -> None:
    rejected = {int(item["t_ms"]) for item in judged if item.get("rejected") and not item.get("hard")}
    if not rejected:
        return
    kept: list[dict[str, Any]] = []
    for segment in segments:
        if kept and int(segment["start_ms"]) in rejected and not segment.get("hard_start"):
            kept[-1]["end_ms"] = segment["end_ms"]
            kept[-1]["hard_end"] = segment.get("hard_end")
            continue
        kept.append(segment)
    segments[:] = kept


def _frames_around(frames: list[dict[str, Any]], moment: int) -> list[dict[str, Any]]:
    before = [frame for frame in frames if int(frame["replayTimeMs"]) < moment][-4:]
    after = [frame for frame in frames if int(frame["replayTimeMs"]) >= moment][:4]
    room = frames_for_budget(8192, 900)
    return (before + after)[:room]


def _boundary_summary(world, moment: int) -> str:
    nearby = [
        f"events.jsonl:{event.line} t={event.t} {event.kind}"
        for event in world.events
        if abs(event.t - moment) <= 4000 and event.kind in {"damage_event", "hurt_animation", "death", "block_change"}
    ]
    text = f"경계 {moment}ms 근처 기록:\n" + ("\n".join(nearby[:12]) if nearby else "피격, 사망, 블록 변경 없음")
    return text[:1200]


def _cache_key(boundary: dict[str, Any], frames: list[dict[str, Any]], summary: str, model: str) -> str:
    blob = json.dumps(
        {
            "prompt": PROMPT_VERSION,
            "model": model,
            "t": boundary["t_ms"],
            "summary": summary,
            "frames": [
                {"file": frame.get("file"), "replay": frame.get("replayTimeMs"), "size": frame.get("size")}
                for frame in frames
            ],
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _read_cache(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return saved if isinstance(saved, dict) else {}


def _write_cache(path: Path, cache: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


def _load_frames(db, project_id: str, replay_id: str) -> list[dict[str, Any]]:
    from cinematic_director.frame_manifest import read_manifest

    videos = [item for item in db.video_list(project_id) if item.get("replay_id") in {None, replay_id}]
    if not videos:
        return []
    frame_set = db.frame_set_latest(project_id, videos[0]["id"])
    if frame_set is None:
        return []
    manifest = read_manifest(Path(frame_set["manifest_path"]))
    if not manifest:
        return []
    folder = Path(frame_set["manifest_path"]).parent
    frames = []
    for frame in manifest.get("frames") or []:
        path = folder / str(frame.get("file") or "")
        if not path.is_file() or frame.get("replayTimeMs") is None:
            continue
        frames.append(
            {
                "path": str(path),
                "file": frame.get("file"),
                "replayTimeMs": int(frame["replayTimeMs"]),
                "size": path.stat().st_size,
            }
        )
    return frames


def _bounded_float(raw: str | None, default: float, low: float, high: float) -> float:
    try:
        value = float(raw) if raw not in (None, "") else default
    except (TypeError, ValueError):
        value = default
    return min(high, max(low, value))
