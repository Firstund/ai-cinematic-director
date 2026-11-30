#!/usr/bin/env python3
"""Multiple images in one request.

Qwen3-VL officially supports multi-image inference in its own chat format:
https://github.com/QwenLM/Qwen3-VL  (README, "Multi image inference")

LM Studio documents:
  - Chat Completions support text and images (plural) on the OpenAI-compat overview
    https://lmstudio.ai/docs/developer/openai-compat
  - Native REST `input` may be an array of text and image objects
    https://lmstudio.ai/docs/developer/rest/chat
  - Python SDK `.respond()` takes images=[...] (a list)
    https://lmstudio.ai/docs/python/llm-prediction/image-input

This script sends two PNG stills in a single user message and asks what differs.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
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
    warn_if_mlx,
    write_result,
)
from make_samples import solid_png  # noqa: E402


PROMPT = (
    "이미지가 두 장입니다. 첫 번째와 두 번째의 주요 색깔이 어떻게 다른지 "
    "한국어로 두 문장 안으로 설명해 주세요."
)


def ensure_images() -> tuple[Path, Path]:
    first = SAMPLES_DIR / "red.png"
    second = SAMPLES_DIR / "blue.png"
    if not first.is_file():
        solid_png(first, (220, 40, 40))
    if not second.is_file():
        solid_png(second, (40, 80, 220))
    return first, second


def main() -> int:
    parser = add_common_args(argparse.ArgumentParser(description="한 요청에 이미지 여러 장 보내기"))
    args = parser.parse_args()

    print_header("03. 여러 이미지 한 번에 입력")
    model, meta = resolve_model(args.model)
    warn_if_mlx(meta.get("info") if isinstance(meta.get("info"), dict) else None)
    print(f"모델: {model}")
    first, second = ensure_images()
    print(f"이미지: {first.name}, {second.name}")

    openai_status, openai_body, openai_raw, openai_elapsed = chat_completions(
        model,
        [
            {
                "role": "user",
                "content": [
                    openai_text_part(PROMPT),
                    openai_image_part(first),
                    openai_image_part(second),
                ],
            }
        ],
        max_tokens=256,
    )
    openai_text = extract_openai_content(openai_body)
    openai_ok = openai_status == 200 and bool(openai_text)
    print(f"\nOpenAI 호환 /v1/chat/completions → HTTP {openai_status}  ({openai_elapsed:.2f}s)")
    print(f"  usage: {usage_snapshot(openai_body)}")
    print(f"  응답: {openai_text if openai_text else openai_raw[:800]}")

    native_status, native_body, native_raw, native_elapsed = native_chat(
        model,
        [
            native_image_part(first),
            native_image_part(second),
            {"type": "text", "content": PROMPT},
        ],
        max_output_tokens=256,
    )
    native_text = extract_native_text(native_body)
    native_stats = extract_native_stats(native_body)
    native_ok = native_status == 200 and bool(native_text)
    print(f"\nREST /api/v1/chat → HTTP {native_status}  ({native_elapsed:.2f}s)")
    if native_stats:
        print(f"  tokens_per_second: {native_stats.get('tokens_per_second')}")
        print(f"  input_tokens: {native_stats.get('input_tokens')}")
        print(f"  total_output_tokens: {native_stats.get('total_output_tokens')}")
    print(f"  응답: {native_text if native_text else native_raw[:800]}")

    ok = openai_ok or native_ok
    result = {
        "check": "03_multi_image",
        "pass": ok,
        "model": model,
        "images": [str(first), str(second)],
        "openai_compat": {
            "http_status": openai_status,
            "elapsed_seconds": round(openai_elapsed, 3),
            "ok": openai_ok,
            "content": openai_text,
            "usage": usage_snapshot(openai_body),
            "error_excerpt": None if openai_ok else openai_raw[:2000],
        },
        "rest_v1": {
            "http_status": native_status,
            "elapsed_seconds": round(native_elapsed, 3),
            "ok": native_ok,
            "content": native_text,
            "stats": native_stats,
            "error_excerpt": None if native_ok else native_raw[:2000],
        },
        "vram_note": "이미지가 늘어나면 컨텍스트와 VRAM 사용량이 커질 수 있습니다. 작업 관리자 값을 RESULTS.md에 적어 주세요.",
    }
    path = write_result("03_multi_image", result)
    print(f"\n결과: {verdict(ok)}")
    print(f"저장: {path}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
