#!/usr/bin/env python3
"""Single-image input test.

Two documented routes are tried:
  1) OpenAI-compatible POST /v1/chat/completions with an image_url part
     (overview: Chat Completions supports text and images)
     https://lmstudio.ai/docs/developer/openai-compat
  2) LM Studio REST POST /api/v1/chat with type=image and data_url
     https://lmstudio.ai/docs/developer/rest/chat

Image formats documented by the official SDK: JPEG, PNG, WebP.
https://lmstudio.ai/docs/python/llm-prediction/image-input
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


PROMPT = "이 이미지의 주요 색깔을 한국어로 한 문장으로 말해 주세요."


def ensure_image() -> Path:
    path = SAMPLES_DIR / "red.png"
    if not path.is_file():
        solid_png(path, (220, 40, 40))
    return path


def main() -> int:
    parser = add_common_args(argparse.ArgumentParser(description="단일 이미지 입력 테스트"))
    parser.add_argument("--image", default=None, help="테스트할 이미지 경로 (기본: samples/red.png)")
    args = parser.parse_args()

    print_header("02. 단일 이미지 입력")
    model, meta = resolve_model(args.model)
    warn_if_mlx(meta.get("info") if isinstance(meta.get("info"), dict) else None)
    print(f"모델: {model}")

    image = Path(args.image) if args.image else ensure_image()
    if not image.is_file():
        print(f"이미지 파일이 없습니다: {image}")
        return 1
    print(f"이미지: {image}")

    openai_status, openai_body, openai_raw, openai_elapsed = chat_completions(
        model,
        [{"role": "user", "content": [openai_text_part(PROMPT), openai_image_part(image)]}],
        max_tokens=256,
    )
    openai_text = extract_openai_content(openai_body)
    openai_ok = openai_status == 200 and bool(openai_text)
    print(f"\nOpenAI 호환 /v1/chat/completions → HTTP {openai_status}  ({openai_elapsed:.2f}s)")
    print(f"  사용량(usage, 있으면 그대로): {usage_snapshot(openai_body)}")
    print(f"  응답: {openai_text if openai_text else openai_raw[:800]}")

    native_status, native_body, native_raw, native_elapsed = native_chat(
        model,
        [native_image_part(image), {"type": "text", "content": PROMPT}],
        max_output_tokens=256,
    )
    native_text = extract_native_text(native_body)
    native_stats = extract_native_stats(native_body)
    native_ok = native_status == 200 and bool(native_text)
    print(f"\nREST /api/v1/chat → HTTP {native_status}  ({native_elapsed:.2f}s)")
    if native_stats:
        # Documented stats: tokens_per_second, time_to_first_token_seconds, ...
        print(f"  tokens_per_second: {native_stats.get('tokens_per_second')}")
        print(f"  time_to_first_token_seconds: {native_stats.get('time_to_first_token_seconds')}")
        print(f"  input_tokens: {native_stats.get('input_tokens')}")
        print(f"  total_output_tokens: {native_stats.get('total_output_tokens')}")
    print(f"  응답: {native_text if native_text else native_raw[:800]}")

    # Pass if at least one documented image route works.
    ok = openai_ok or native_ok
    result = {
        "check": "02_single_image",
        "pass": ok,
        "model": model,
        "image": str(image),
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
        "vram_note": "VRAM은 이 API 응답에 없습니다. 작업 관리자 GPU 전용 메모리를 RESULTS.md에 적어 주세요.",
    }
    path = write_result("02_single_image", result)
    print(f"\n결과: {verdict(ok)}")
    if openai_ok != native_ok:
        print("참고: 한쪽 경로만 성공했습니다. RESULTS.md에 어떤 쪽이 됐는지 적어 주세요.")
    print(f"저장: {path}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
