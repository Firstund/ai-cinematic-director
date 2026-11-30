#!/usr/bin/env python3
"""Structured JSON output via response_format.json_schema.

Official docs:
  https://lmstudio.ai/docs/developer/openai-compat/structured-output

Documented request shape for POST /v1/chat/completions:

  response_format: {
    "type": "json_schema",
    "json_schema": {
      "name": "...",
      "strict": "true",   # string in the official curl example
      "schema": { ... }
    }
  }

The JSON object comes back as a string in choices[0].message.content
and must be parsed. Official note: not all models can do structured
output, particularly those below 7B parameters — a 4B fallback may fail.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    add_common_args,
    chat_completions,
    extract_openai_content,
    print_header,
    resolve_model,
    usage_snapshot,
    verdict,
    write_result,
)


# Schema used for *our* test payload. This is not an LM Studio built-in schema.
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

# Matches the official curl example field-for-field.
# https://lmstudio.ai/docs/developer/openai-compat/structured-output
RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "event_list",
        "strict": "true",
        "schema": EVENT_SCHEMA,
    },
}

PROMPT = (
    "가상 장면 두 개를 JSON으로만 답하세요. "
    "각 장면은 start, end, description 필드를 가집니다. "
    "시간은 00:00:00.000 형식이고, 첫 장면은 0초부터 2초, 둘째는 2초부터 4초로 하세요."
)


def try_parse_json(text: str | None) -> tuple[object | None, str | None]:
    if not text or not text.strip():
        return None, "빈 응답"
    stripped = text.strip()
    try:
        return json.loads(stripped), None
    except json.JSONDecodeError:
        pass
    # Some models wrap JSON in a markdown fence even when asked not to.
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


def main() -> int:
    parser = add_common_args(argparse.ArgumentParser(description="response_format JSON 스키마 테스트"))
    args = parser.parse_args()

    print_header("05. 구조화 JSON 출력 (response_format.json_schema)")
    model, meta = resolve_model(args.model)
    print(f"모델: {model}")
    info = meta.get("info") if isinstance(meta.get("info"), dict) else {}
    params = info.get("params_string") if isinstance(info, dict) else None
    if params and str(params).startswith("4"):
        print(
            "주의: LM Studio 문서는 7B 미만 모델은 구조화 출력을 못 할 수 있다고 합니다. "
            "4B 대체 모델에서는 이 테스트가 실패할 수 있습니다."
        )

    status, body, raw, elapsed = chat_completions(
        model,
        [
            {
                "role": "system",
                "content": "You output only JSON that matches the provided schema.",
            },
            {"role": "user", "content": PROMPT},
        ],
        temperature=0.2,
        max_tokens=400,
        response_format=RESPONSE_FORMAT,
    )
    text = extract_openai_content(body)
    parsed, parse_note = try_parse_json(text)
    schema_ok, schema_note = validate_events(parsed) if parsed is not None else (False, parse_note or "파싱 실패")
    format_accepted = status == 200
    print(f"\n/v1/chat/completions + response_format.json_schema → HTTP {status}  ({elapsed:.2f}s)")
    print(f"  usage: {usage_snapshot(body)}")
    print(f"  원문: {text if text else raw[:800]}")
    print(f"  파싱: {parse_note or '바로 파싱됨'}")
    print(f"  스키마 검사: {schema_note}")

    # If the server rejected response_format, try a plain prompt as a fallback observation.
    fallback = None
    if status != 200:
        print("\nresponse_format 이 거절되어, 같은 질문을 형식 없이 한 번 더 보냅니다 (참고용).")
        status2, body2, raw2, elapsed2 = chat_completions(
            model,
            [{"role": "user", "content": PROMPT + " JSON만 출력하세요."}],
            temperature=0.2,
            max_tokens=400,
        )
        text2 = extract_openai_content(body2)
        parsed2, note2 = try_parse_json(text2)
        fallback = {
            "http_status": status2,
            "elapsed_seconds": round(elapsed2, 3),
            "content": text2,
            "parsed": parsed2,
            "parse_note": note2,
            "error_excerpt": None if status2 == 200 else raw2[:2000],
        }
        print(f"  형식 없는 요청 → HTTP {status2}  ({elapsed2:.2f}s)  파싱: {note2}")

    ok = format_accepted and schema_ok
    result = {
        "check": "05_structured_json",
        "pass": ok,
        "model": model,
        "response_format_accepted": format_accepted,
        "json_parsed": parsed is not None,
        "schema_ok": schema_ok,
        "http_status": status,
        "elapsed_seconds": round(elapsed, 3),
        "content": text,
        "parsed": parsed,
        "parse_note": parse_note,
        "schema_note": schema_note,
        "usage": usage_snapshot(body),
        "error_excerpt": None if format_accepted else raw[:2000],
        "plain_prompt_fallback": fallback,
        "docs_warning": "Not all models are capable of structured output, particularly LLMs below 7B parameters.",
    }
    path = write_result("05_structured_json", result)
    print(f"\n결과: {verdict(ok)}")
    print(f"저장: {path}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
