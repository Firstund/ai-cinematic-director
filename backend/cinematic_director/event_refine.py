"""Refine raw record events once analysis frames exist.

The extractor's events.jsonl stays the raw first pass and is never rewritten.
This module writes a versioned JSON file beside the project. Segmentation and
the nearby-event view read the current version when one is active.

Visual signals are 64x36 color difference, brightness, and frame-difference
motion. They are guesses. Qwen3-VL only sees ambiguous items, a few frames at
a time, and a failed answer keeps the heuristic.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from cinematic_director.analysis_schema import parse_json_object, response_format, validate_schema
from cinematic_director.db import new_id, utcnow
from cinematic_director.errors import JobCancelled, UserFacingError
from cinematic_director.lm_client import LmClient, frames_for_budget
from cinematic_director.scene_analyze import SYSTEM_KO, _data_url
from cinematic_director.segment_events import GameEvent, World, load_world
from cinematic_director.visual_bounds import score_detail

EVENT_SCHEMA = "event_judgement"
PROMPT_VERSION = "phase3-event-v1"
MAX_VLM = 12
CLUSTER_MS = 1_200
PEAK_SCORE = 0.22
VISUAL_ONLY_SCORE = 0.34
STATIC_DIFF = 0.05
STATIC_MIN_MS = 8_000

NOTABLE = {"damage_event", "hurt_animation", "death", "block_change", "combat"}
NOISE = {"health", "sound", "animation"}
RECORD_PRIORITY = ("death", "damage_event", "hurt_animation", "block_change", "combat", "health", "sound", "animation")
RECORD_KIND = {
    "death": "death",
    "damage_event": "damage",
    "hurt_animation": "damage",
    "block_change": "block",
    "combat": "damage",
    "health": "health",
    "sound": "unknown",
    "animation": "unknown",
}
GAME_KIND = {
    "death": "death",
    "damage": "damage_event",
    "block": "block_change",
    "health": "health",
}
LABELS = {
    "damage": "피해",
    "death": "사망",
    "block": "블록",
    "flash": "번쩍임",
    "scene_change": "장면 변화",
    "motion": "큰 움직임",
    "gui": "화면 UI",
    "idle": "정지",
    "dark": "밝기 변화",
    "health": "체력",
    "unknown": "불확실",
}
SEGMENT_KIND = {"idle": "rest", "death": "combat", "damage": "combat", "block": "build"}

NOTICE_AI = "게임 기록과 64x36 화면 변화를 맞춰 사건을 다듬었고, 애매한 항목만 모델에 확인했습니다. 이 판단은 잠정입니다."
NOTICE_NO_VLM = "LM Studio에 연결하지 못해, 게임 기록과 화면 변화만으로 사건을 다듬었습니다. 이 판단은 잠정입니다."
NOTICE_AI_OFF = "AI 확인이 꺼져 있어, 게임 기록과 화면 변화만으로 사건을 다듬었습니다. 이 판단은 잠정입니다."
NOTICE_AGREE = "게임 기록과 화면 변화를 맞춰 사건을 다듬었습니다. 애매한 항목이 없어 모델 확인은 건너뛰었습니다."
NOTICE_NO_FRAMES = "분석 프레임이 없어 사건을 다듬지 못했습니다. 영상을 넣고 프레임을 뽑으세요."


def refinement_dir(workspace: Path, replay_id: str) -> Path:
    return workspace / "event-refinements" / replay_id


def load_current(workspace: Path, replay_id: str, extraction_sha: str | None = None) -> dict[str, Any] | None:
    folder = refinement_dir(workspace, replay_id)
    pointer = folder / "current.json"
    if not pointer.is_file():
        return None
    try:
        version = json.loads(pointer.read_text(encoding="utf-8")).get("version")
    except json.JSONDecodeError:
        return None
    if not isinstance(version, int):
        return None
    path = folder / f"v{version:03d}.json"
    if not path.is_file():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    if not isinstance(document, dict):
        return None
    if extraction_sha and document.get("extractionSha") not in {None, extraction_sha}:
        return None
    return document


def list_versions(workspace: Path, replay_id: str) -> list[int]:
    folder = refinement_dir(workspace, replay_id)
    found = []
    if not folder.is_dir():
        return found
    for path in folder.glob("v*.json"):
        try:
            found.append(int(path.stem[1:]))
        except ValueError:
            continue
    return sorted(found)


def save_refinement(workspace: Path, replay_id: str, document: dict[str, Any]) -> dict[str, Any]:
    folder = refinement_dir(workspace, replay_id)
    folder.mkdir(parents=True, exist_ok=True)
    version = (list_versions(workspace, replay_id)[-1] + 1) if list_versions(workspace, replay_id) else 1
    document = {**document, "version": version, "replayId": replay_id}
    (folder / f"v{version:03d}.json").write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (folder / "current.json").write_text(json.dumps({"version": version}) + "\n", encoding="utf-8")
    return document


def revert_refinement(workspace: Path, replay_id: str) -> dict[str, Any]:
    folder = refinement_dir(workspace, replay_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "current.json").write_text(json.dumps({"version": None}) + "\n", encoding="utf-8")
    return {"reverted": True, "versions": list_versions(workspace, replay_id)}


def build_refinement(
    raw_events: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    *,
    duration_ms: int,
    tolerance_ms: int,
) -> dict[str, Any]:
    """Snap record events to a nearby visual peak and add visual-only guesses."""
    kept: list[dict[str, Any]] = []
    dropped_noise = 0
    for group in _clusters(raw_events):
        center = int(round(sum(int(item["t"]) for item in group) / len(group)))
        peak = _peak_near(samples, center, tolerance_ms)
        notable = [item for item in group if item["kind"] in NOTABLE]
        record = _primary(notable or group)
        if not notable and peak is None:
            dropped_noise += len(group)
            continue
        if peak is not None:
            kind = RECORD_KIND.get(record["kind"], "unknown") if notable else _guess_visual(peak)
            provenance = ["record", "visual"]
            confidence = 0.74 if notable else 0.52
            reason = _snap_reason(record, peak, notable)
            moment = int(peak["replay_ms"])
            confirmed = True
        else:
            kind = RECORD_KIND.get(record["kind"], "unknown")
            provenance = ["record"]
            confidence = 0.36
            reason = "이 시각 근처 화면에서는 색, 밝기, 움직임 변화가 뚜렷하지 않습니다."
            moment = center
            confirmed = False
        kept.append(_event(moment, kind, provenance, confidence, reason, record, confirmed, center))
    occupied = [int(item["t"]) for item in kept]
    for candidate in _visual_only(samples, occupied, tolerance_ms):
        kept.append(candidate)
    kept.sort(key=lambda item: int(item["t"]))
    return {"events": [item for item in kept if 0 < int(item["t"]) <= duration_ms], "droppedNoise": dropped_noise}


def overlay_world(world: World, document: dict[str, Any] | None) -> World:
    """Use refined damage, death, and block times. Other gameplay still comes from records."""
    if not document:
        return world
    events: list[GameEvent] = []
    for index, item in enumerate(document.get("events") or [], start=1):
        kind = GAME_KIND.get(str(item.get("kind") or ""))
        record_kind = item.get("recordKind")
        if kind is None and record_kind in {"damage_event", "hurt_animation", "death", "block_change"}:
            kind = str(record_kind)
        if kind not in {"damage_event", "hurt_animation", "death", "block_change"}:
            continue
        events.append(GameEvent(t=int(item["t"]), kind=kind, line=index))
    return replace(world, events=events)


def extra_candidates(document: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not document:
        return []
    found = []
    for item in document.get("events") or []:
        if "visual" not in (item.get("provenance") or []) and "ai" not in (item.get("provenance") or []):
            continue
        found.append(
            {
                "t_ms": int(item["t"]),
                "score": float(item.get("confidence") or 0.4),
                "source": "event",
                "kind": SEGMENT_KIND.get(str(item.get("kind") or "")),
                "hard": item.get("recordKind") == "death" or item.get("kind") == "death",
                "reason": str(item.get("reason") or "다듬은 사건"),
            }
        )
    return found


def run_event_refinement(
    *,
    workspace: Path,
    extraction_dir: Path,
    extraction_sha: str | None,
    replay_id: str,
    frames: list[dict[str, Any]],
    ffmpeg: str | None,
    tolerance_ms: int,
    use_ai: bool,
    lm_ready: dict[str, Any] | None,
    cancel: Callable[[], bool],
    progress: Callable[[int, int, str], None],
    log: Callable[[str, str], None],
) -> dict[str, Any]:
    if not frames:
        raise UserFacingError(NOTICE_NO_FRAMES, code="no_frames")
    progress(1, 4, "뽑힌 프레임의 색과 움직임을 계산합니다.")
    samples = score_detail(frames, ffmpeg) or []
    if not samples:
        log("warning", "화면 변화를 계산하지 못했습니다. 기록 사건만 낮은 확신으로 남깁니다.")
    world = load_world(extraction_dir)
    raw = [
        {"t": event.t, "kind": event.kind, "line": event.line, "entityId": event.entity_id}
        for event in world.events
        if event.t > 0
    ]
    progress(2, 4, "기록 사건과 화면 변화를 맞춥니다.")
    built = build_refinement(raw, samples, duration_ms=world.duration_ms, tolerance_ms=tolerance_ms)
    events = built["events"]
    notice = NOTICE_AGREE if samples else "화면 변화를 계산하지 못해 기록 사건만 낮은 확신으로 남겼습니다."
    model = None
    ready = use_ai and lm_ready is not None and bool(samples)
    if use_ai and lm_ready is None and samples:
        notice = NOTICE_NO_VLM
        log("info", notice)
    elif not use_ai and samples:
        notice = NOTICE_AI_OFF
        log("info", notice)
    ambiguous = [item for item in events if _needs_model(item)]
    if ready and ambiguous:
        notice = NOTICE_AI
        chosen = ambiguous[:MAX_VLM]
        if len(ambiguous) > MAX_VLM:
            log("info", f"애매한 사건 {len(ambiguous)}개 중 {MAX_VLM}개만 모델에 확인합니다.")
        client = LmClient(lm_ready["base_url"], lm_ready["api_key"], lm_ready["model"], timeout_s=180, cancel=cancel)
        model = lm_ready["model"]
        for index, item in enumerate(chosen, start=1):
            if cancel():
                raise JobCancelled()
            progress(3, 4, f"애매한 사건 {index}/{len(chosen)}를 모델에 확인합니다.")
            try:
                judgement = judge_event(client, item, _frames_around(frames, int(item["t"])), _summary(world, int(item["t"])), world.duration_ms)
            except JobCancelled:
                raise
            except UserFacingError as exc:
                log("warning", exc.message)
                judgement = None
            _apply_judgement(item, judgement, tolerance_ms, world.duration_ms)
        events = [item for item in events if not item.get("dropped")]
    elif ready:
        log("info", "애매한 사건이 없어 모델 확인은 건너뜁니다.")
    progress(4, 4, "다듬은 사건을 저장합니다. 원본 기록은 그대로 둡니다.")
    document = {
        "format": "ai-cinematic-director.event-refinement",
        "formatVersion": 1,
        "notReplayModFormat": True,
        "createdAt": utcnow(),
        "extractionSha": extraction_sha,
        "notice": notice,
        "model": model,
        "signal": "64x36 histogram, brightness, frame difference",
        "promptVersion": PROMPT_VERSION,
        "droppedNoise": built["droppedNoise"],
        "events": events,
    }
    saved = save_refinement(workspace, replay_id, document)
    log("info", notice)
    return {"notice": notice, "version": saved["version"], "events": len(events), "droppedNoise": built["droppedNoise"]}


def judge_event(
    client: LmClient,
    event: dict[str, Any],
    frames: list[dict[str, Any]],
    summary: str,
    duration_ms: int,
) -> dict[str, Any] | None:
    prompt = (
        "아래 프레임은 사건 후보 앞뒤입니다. 게임 기록에 없는 사건은 만들지 마세요. "
        "화면 변화만 있으면 kind는 flash, scene_change, motion, gui, idle, dark, unknown 중 하나입니다.\n"
        f"후보 시각: {event['t']}ms. 종류 후보: {event.get('kind')}. 이유 후보: {event.get('reason')}\n"
        f"리플레이 길이: {duration_ms}ms\n{summary}"
    )
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    room = frames_for_budget(8192, 900)
    for frame in frames[: min(6, room)]:
        content.append({"type": "text", "text": f"replay_ms {int(frame['replayTimeMs'])} frame:{frame.get('file')}"})
        content.append({"type": "image_url", "image_url": {"url": _data_url(Path(frame["path"]))}})
    messages = [{"role": "system", "content": SYSTEM_KO}, {"role": "user", "content": content}]
    last_errors: list[str] = []
    for _attempt in range(2):
        raw = client.complete(messages, response_format=response_format(EVENT_SCHEMA), temperature=0.2, max_tokens=400)
        parsed, error = parse_json_object(raw)
        if parsed is None:
            last_errors = [error or "JSON이 아닙니다."]
            continue
        schema_errors = validate_schema(EVENT_SCHEMA, parsed)
        if schema_errors:
            last_errors = schema_errors
            continue
        return parsed
    event["fallback"] = "; ".join(last_errors[:3])
    return None


def public_event(item: dict[str, Any]) -> dict[str, Any]:
    provenance = list(item.get("provenance") or [])
    return {
        "id": item.get("id"),
        "t": int(item["t"]),
        "kind": item.get("kind"),
        "label": LABELS.get(str(item.get("kind")), item.get("kind")),
        "provenance": provenance,
        "provenanceLabel": _provenance_label(provenance),
        "confidence": item.get("confidence"),
        "reason": item.get("reason"),
        "visuallyConfirmed": bool(item.get("visuallyConfirmed")),
        "recordRef": item.get("recordRef"),
        "recordKind": item.get("recordKind"),
        "fallback": item.get("fallback"),
        "tRecord": item.get("tRecord"),
    }


def _apply_judgement(event: dict[str, Any], judgement: dict[str, Any] | None, tolerance_ms: int, duration_ms: int) -> None:
    if judgement is None:
        if not event.get("fallback"):
            event["fallback"] = "모델 응답이 없어 화면과 기록을 맞춘 결과를 유지했습니다."
        return
    provenance = list(event.get("provenance") or [])
    if "ai" not in provenance:
        provenance.append("ai")
    event["provenance"] = provenance
    event["reason"] = judgement.get("reason") or event.get("reason")
    event["confidence"] = round(min(1.0, max(0.0, float(judgement.get("confidence") or event.get("confidence") or 0))), 3)
    proposed = int(judgement.get("t_ms") or event["t"])
    if abs(proposed - int(event["tRecord"] or event["t"])) <= tolerance_ms and 0 < proposed <= duration_ms:
        event["t"] = proposed
    if judgement.get("kind") in LABELS:
        event["kind"] = judgement["kind"]
        event["label"] = LABELS[event["kind"]]
    if not judgement.get("keep"):
        if event.get("recordKind") == "death":
            event["confidence"] = min(float(event["confidence"]), 0.4)
            event["visuallyConfirmed"] = False
            return
        event["dropped"] = True


def _needs_model(event: dict[str, Any]) -> bool:
    if event.get("recordKind") == "death" and event.get("visuallyConfirmed"):
        return False
    if not event.get("visuallyConfirmed"):
        return True
    return "record" not in (event.get("provenance") or []) or float(event.get("confidence") or 0) < 0.6


def _event(
    moment: int,
    kind: str,
    provenance: list[str],
    confidence: float,
    reason: str,
    record: dict[str, Any],
    confirmed: bool,
    record_t: int,
) -> dict[str, Any]:
    return {
        "id": new_id(),
        "t": moment,
        "tRecord": record_t,
        "kind": kind,
        "label": LABELS.get(kind, kind),
        "provenance": provenance,
        "confidence": confidence,
        "reason": reason,
        "visuallyConfirmed": confirmed,
        "recordRef": f"events.jsonl:{record['line']}" if record.get("line") else None,
        "recordKind": record.get("kind"),
        "entityId": record.get("entityId"),
        "fallback": None,
    }


def _clusters(events: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    ordered = sorted(events, key=lambda item: int(item["t"]))
    groups: list[list[dict[str, Any]]] = []
    for item in ordered:
        if not groups or int(item["t"]) - int(groups[-1][0]["t"]) > CLUSTER_MS:
            groups.append([item])
        else:
            groups[-1].append(item)
    return groups


def _primary(group: list[dict[str, Any]]) -> dict[str, Any]:
    rank = {kind: index for index, kind in enumerate(RECORD_PRIORITY)}
    return sorted(group, key=lambda item: rank.get(item["kind"], 99))[0]


def _peak_near(samples: list[dict[str, Any]], center: int, tolerance_ms: int) -> dict[str, Any] | None:
    window = [item for item in samples if abs(int(item["replay_ms"]) - center) <= tolerance_ms and int(item["replay_ms"]) > 0]
    if not window:
        return None
    best = max(window, key=_strength)
    if _strength(best) < PEAK_SCORE:
        return None
    return best


def _strength(sample: dict[str, Any]) -> float:
    return max(float(sample.get("diff") or 0), float(sample.get("motion") or 0), abs(float(sample.get("brightness_delta") or 0)))


def _guess_visual(sample: dict[str, Any]) -> str:
    diff = float(sample.get("diff") or 0)
    motion = float(sample.get("motion") or 0)
    bright = abs(float(sample.get("brightness_delta") or 0))
    if bright >= 0.22 and motion < 0.2:
        return "flash"
    if motion >= 0.16 and diff < 0.25:
        return "motion"
    if diff >= 0.35 and motion < 0.08:
        return "gui"
    if bright >= 0.12 and diff < 0.2:
        return "dark"
    return "scene_change"


def _visual_only(samples: list[dict[str, Any]], occupied: list[int], tolerance_ms: int) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    static_start: int | None = None
    previous_ms: int | None = None
    for sample in samples:
        moment = int(sample["replay_ms"])
        if _strength(sample) >= VISUAL_ONLY_SCORE and not any(abs(moment - item) <= tolerance_ms for item in occupied):
            if not found or abs(moment - int(found[-1]["t"])) > CLUSTER_MS:
                kind = _guess_visual(sample)
                found.append(
                    _event(
                        moment,
                        kind,
                        ["visual"],
                        0.48,
                        _visual_reason(kind),
                        {},
                        True,
                        moment,
                    )
                )
            static_start = None
        elif float(sample.get("diff") or 0) < STATIC_DIFF and float(sample.get("motion") or 0) < 0.04:
            if static_start is None:
                static_start = moment
        else:
            static_start = None
        previous_ms = moment
    if static_start is not None and previous_ms is not None and previous_ms - static_start >= STATIC_MIN_MS:
        if not any(abs(previous_ms - item) <= tolerance_ms for item in occupied):
            found.append(
                _event(
                    previous_ms,
                    "idle",
                    ["visual"],
                    0.5,
                    "화면이 한동안 거의 변하지 않았습니다.",
                    {},
                    True,
                    previous_ms,
                )
            )
    return found


def _snap_reason(record: dict[str, Any], peak: dict[str, Any], notable: list[dict[str, Any]]) -> str:
    label = LABELS.get(RECORD_KIND.get(record["kind"], ""), "기록")
    if notable:
        return f"{label} 기록을 화면 변화가 큰 {int(peak['replay_ms'])}ms 쪽으로 맞췄습니다."
    return f"체력·소리처럼 잦은 기록 옆에 화면 변화가 있어 {int(peak['replay_ms'])}ms 를 사건 후보로 남겼습니다."


def _visual_reason(kind: str) -> str:
    return {
        "flash": "밝기가 갑자기 바뀌었습니다. 폭발이나 번쩍임일 수 있으나 기록으로는 확인하지 못했습니다.",
        "motion": "화면이 크게 움직였습니다. 기록에는 같은 시각의 뚜렷한 사건이 없습니다.",
        "gui": "색은 바뀌었지만 움직임은 작습니다. 인벤토리 같은 화면일 수 있습니다.",
        "dark": "밝기만 뚜렷이 바뀌었습니다.",
        "scene_change": "화면 색이 크게 바뀌었습니다. 장면이 바뀌었을 수 있으나 기록으로는 확인하지 못했습니다.",
    }.get(kind, "화면 변화가 커서 사건 후보로 남겼습니다. 기록에는 같은 시각의 사건이 없습니다.")


def _summary(world: World, moment: int) -> str:
    nearby = [
        f"events.jsonl:{event.line} t={event.t} {event.kind}"
        for event in world.events
        if abs(event.t - moment) <= 4000 and event.kind in NOTABLE | NOISE
    ]
    text = f"시각 {moment}ms 근처 기록:\n" + ("\n".join(nearby[:12]) if nearby else "이 시각 근처의 기록 사건이 없습니다.")
    return text[:1200]


def _frames_around(frames: list[dict[str, Any]], moment: int) -> list[dict[str, Any]]:
    before = [frame for frame in frames if int(frame["replayTimeMs"]) < moment][-3:]
    after = [frame for frame in frames if int(frame["replayTimeMs"]) >= moment][:3]
    return before + after


def _provenance_label(provenance: list[str]) -> str:
    base = "둘 다" if "record" in provenance and "visual" in provenance else "기록" if "record" in provenance else "화면"
    if "ai" in provenance:
        return f"{base} · AI 확인"
    return base
