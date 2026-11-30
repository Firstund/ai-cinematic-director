#!/usr/bin/env python3
"""Timestamped frame-sequence test (the planned fallback if MP4 is unsupported).

Flow, matching the project spec:
  1. FFmpeg extracts frames from an MP4 at N fps.
  2. Each frame is labeled "Frame 001: 00:00:00.000" and sent in order
     as multiple images in one request.
  3. The model is asked for a JSON event list.
  4. The script validates that the reply is JSON.

Uses the documented image path (JPEG/PNG/WebP image_url / data_url),
plus optional response_format.json_schema when structured output works.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    FRAMES_DIR,
    SAMPLES_DIR,
    add_common_args,
    chat_completions,
    extract_native_stats,
    extract_native_text,
    extract_openai_content,
    native_chat,
    native_image_part,
    openai_image_part,
    openai_text_part,
    print_header,
    resolve_model,
    usage_snapshot,
    verdict,
    write_result,
)
from make_samples import extract_frames, make_mp4  # noqa: E402


EVENT_SCHEMA = {
    "type": "object",
    "properties": {
        "events": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "string"},
                    "end": {"type": "string"},
                    "description": {"type": "string"},
                },
                "required": ["start", "end", "description"],
            },
        }
    },
    "required": ["events"],
}

RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "event_list",
        "strict": "true",
        "schema": EVENT_SCHEMA,
    },
}


def try_parse_json(text: str | None) -> tuple[object | None, str | None]:
    if not text or not text.strip():
        return None, "빈 응답"
    stripped = text.strip()
    try:
        return json.loads(stripped), None
    except json.JSONDecodeError:
        pass
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", stripped, re.DOTALL)
    if fenced:
        try:
            return json.loads(fenced.group(1)), "markdown 코드 블록 안에서 파싱함"
        except json.JSONDecodeError as exc:
            return None, f"코드 블록 JSON 파싱 실패: {exc}"
    start, end = stripped.find("{"), stripped.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(stripped[start : end + 1]), "앞뒤 문구를 잘라 파싱함"
        except json.JSONDecodeError as exc:
            return None, f"잘라낸 JSON 파싱 실패: {exc}"
    return None, "JSON 객체를 찾지 못함"


def validate_events(payload: object) -> tuple[bool, str]:
    if not isinstance(payload, dict):
        return False, "최상위가 객체가 아님"
    events = payload.get("events")
    if not isinstance(events, list) or not events:
        return False, "events 배열이 없거나 비어 있음"
    for item in events:
        if not isinstance(item, dict):
            return False, "events 항목이 객체가 아님"
        for key in ("start", "end", "description"):
            if key not in item:
                return False, f"필수 키 없음: {key}"
    return True, f"events {len(events)}개 확인"


def build_prompt(labeled: list[tuple[Path, str]]) -> str:
    lines = [
        "아래 프레임은 한 영상의 시간 순서입니다. 각 이미지 앞의 라벨이 그 프레임의 시각입니다.",
        "사건이 바뀌는 구간을 찾아 JSON만 출력하세요. 스키마:",
        '{ "events": [ { "start": "00:00:00.000", "end": "00:00:01.000", "description": "..." } ] }',
        "시간은 라벨과 같은 00:00:00.000 형식을 쓰세요.",
        "",
        "프레임 목록:",
    ]
    for index, (_path, stamp) in enumerate(labeled, start=1):
        lines.append(f"Frame {index:03d}: {stamp}")
    return "\n".join(lines)


def main() -> int:
    parser = add_common_args(argparse.ArgumentParser(description="타임스탬프 프레임 시퀀스 → JSON 사건 목록"))
    parser.add_argument("--video", default=None, help="입력 MP4 (기본: samples/sample.mp4)")
    parser.add_argument("--fps", type=float, default=2.0, help="초당 추출 프레임 수 (기본 2, 즉 0.5초 간격)")
    parser.add_argument("--max-frames", type=int, default=8, help="한 요청에 넣을 최대 프레임 수 (VRAM 보호)")
    parser.add_argument("--no-schema", action="store_true", help="response_format 없이 요청합니다.")
    args = parser.parse_args()

    print_header("06. 타임스탬프 프레임 시퀀스 (FFmpeg → 여러 이미지 → JSON)")
    model, _meta = resolve_model(args.model)
    print(f"모델: {model}")

    video = Path(args.video) if args.video else (SAMPLES_DIR / "sample.mp4")
    if not video.is_file():
        print("샘플 MP4가 없어 새로 만듭니다.")
        make_mp4(video)

    labeled = extract_frames(video, FRAMES_DIR, args.fps)
    if not labeled:
        print("프레임이 하나도 추출되지 않았습니다.")
        return 1
    if len(labeled) > args.max_frames:
        print(
            f"추출된 프레임 {len(labeled)}개 중 앞 {args.max_frames}개만 보냅니다. "
            f"(--max-frames 로 바꿀 수 있습니다. 프레임이 많으면 VRAM이 부족해질 수 있습니다.)"
        )
        labeled = labeled[: args.max_frames]

    print("추출된 프레임:")
    content_parts = []
    native_parts = []
    prompt = build_prompt(labeled)
    content_parts.append(openai_text_part(prompt))
    native_parts.append({"type": "text", "content": prompt})
    for index, (path, stamp) in enumerate(labeled, start=1):
        label = f"Frame {index:03d}: {stamp}"
        print(f"  {label}  →  {path.name}")
        # Put a text label immediately before each image so the model can align them.
        content_parts.append(openai_text_part(label))
        content_parts.append(openai_image_part(path))
        native_parts.append({"type": "text", "content": label})
        native_parts.append(native_image_part(path))

    response_format = None if args.no_schema else RESPONSE_FORMAT
    status, body, raw, elapsed = chat_completions(
        model,
        [{"role": "user", "content": content_parts}],
        temperature=0.2,
        max_tokens=700,
        response_format=response_format,
        timeout=900,
    )
    text = extract_openai_content(body)
    parsed, parse_note = try_parse_json(text)
    schema_ok, schema_note = validate_events(parsed) if parsed is not None else (False, parse_note or "파싱 실패")

    print(f"\nOpenAI 호환 /v1/chat/completions → HTTP {status}  ({elapsed:.2f}s)")
    print(f"  usage: {usage_snapshot(body)}")
    print(f"  원문: {text if text else raw[:800]}")
    print(f"  파싱: {parse_note or '바로 파싱됨'}")
    print(f"  스키마 검사: {schema_note}")

    # Native REST does not document response_format; use it for tok/s if the OpenAI path worked
    # or as a second attempt if it failed. Always try so VRAM-side tok/s can be recorded.
    native_status, native_body, native_raw, native_elapsed = native_chat(
        model,
        native_parts,
        system_prompt="Reply with JSON only, using keys events, start, end, description.",
        temperature=0.2,
        max_output_tokens=700,
        timeout=900,
    )
    native_text = extract_native_text(native_body)
    native_stats = extract_native_stats(native_body)
    native_parsed, native_parse_note = try_parse_json(native_text)
    native_ok, native_schema_note = (
        validate_events(native_parsed) if native_parsed is not None else (False, native_parse_note or "파싱 실패")
    )
    print(f"\nREST /api/v1/chat (참고, response_format 문서 없음) → HTTP {native_status}  ({native_elapsed:.2f}s)")
    if native_stats:
        print(f"  tokens_per_second: {native_stats.get('tokens_per_second')}")
        print(f"  time_to_first_token_seconds: {native_stats.get('time_to_first_token_seconds')}")
        print(f"  input_tokens: {native_stats.get('input_tokens')}")
        print(f"  total_output_tokens: {native_stats.get('total_output_tokens')}")
    print(f"  파싱: {native_parse_note or '바로 파싱됨'} / {native_schema_note}")
    if native_text and not native_ok:
        print(f"  원문: {native_text[:800]}")

    ok = (status == 200 and schema_ok) or (native_status == 200 and native_ok)
    result = {
        "check": "06_frames_timeline",
        "pass": ok,
        "model": model,
        "video": str(video),
        "fps": args.fps,
        "frames": [{"file": p.name, "label": f"Frame {i:03d}: {stamp}"} for i, (p, stamp) in enumerate(labeled, start=1)],
        "openai_compat": {
            "http_status": status,
            "elapsed_seconds": round(elapsed, 3),
            "used_response_format": response_format is not None,
            "content": text,
            "parsed": parsed,
            "parse_note": parse_note,
            "schema_ok": schema_ok,
            "schema_note": schema_note,
            "usage": usage_snapshot(body),
            "error_excerpt": None if status == 200 else raw[:2000],
        },
        "rest_v1": {
            "http_status": native_status,
            "elapsed_seconds": round(native_elapsed, 3),
            "content": native_text,
            "parsed": native_parsed,
            "parse_note": native_parse_note,
            "schema_ok": native_ok,
            "schema_note": native_schema_note,
            "stats": native_stats,
            "error_excerpt": None if native_status == 200 else native_raw[:2000],
        },
        "vram_note": "프레임을 여러 장 넣으면 VRAM이 크게 늘 수 있습니다. 작업 관리자 값을 RESULTS.md에 적어 주세요.",
    }
    path = write_result("06_frames_timeline", result)
    print(f"\n결과: {verdict(ok)}")
    print(f"저장: {path}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
