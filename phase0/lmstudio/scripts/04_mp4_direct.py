#!/usr/bin/env python3
"""Honest MP4 / video direct-input probe.

What the docs actually say:

* Qwen3-VL itself can take video in the official Transformers / cookbook API
  (`type: "video"`, a path or URL). See
  https://github.com/QwenLM/Qwen3-VL  (README, "Video inference")
  and the Hugging Face model card https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct
* LM Studio's documented HTTP APIs do **not** list a video or MP4 field.
  - OpenAI-compat overview: "Chat Completions (text and images)"
    https://lmstudio.ai/docs/developer/openai-compat
  - Chat Completions payload parameters do not mention video
    https://lmstudio.ai/docs/developer/openai-compat/chat-completions
  - Native REST documents input types `text` and `image` (data_url) only
    https://lmstudio.ai/docs/developer/rest/chat
  - Official Python/TS image-input docs: JPEG, PNG, WebP only
    https://lmstudio.ai/docs/python/llm-prediction/image-input

So a direct MP4 upload is expected to be unsupported in LM Studio's API.
This script still tries a few payloads and records the raw HTTP status and
body. Success would be surprising and useful; failure is the expected
outcome and is not a broken setup.

A passing "documented-behavior" result means the server rejected or ignored
undocumented video payloads rather than hanging forever. The RESULTS.md
template has a separate line for "unexpected success" if MP4 actually works.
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
    extract_native_text,
    extract_openai_content,
    file_to_data_url,
    native_chat,
    openai_text_part,
    print_header,
    resolve_model,
    verdict,
    write_result,
)
from make_samples import make_mp4  # noqa: E402


PROMPT = "이 영상을 간단히 설명해 주세요."


def ensure_video() -> Path:
    path = SAMPLES_DIR / "sample.mp4"
    if not path.is_file():
        make_mp4(path)
    return path


def excerpt(raw: str, limit: int = 1500) -> str:
    return raw if len(raw) <= limit else raw[:limit] + "…"


def main() -> int:
    parser = add_common_args(argparse.ArgumentParser(description="MP4 직접 입력 확인 (문서상 미지원 가능성 높음)"))
    parser.add_argument("--video", default=None, help="테스트할 MP4 경로 (기본: samples/sample.mp4)")
    args = parser.parse_args()

    print_header("04. MP4 직접 입력 (문서에는 없음, 실패가 기본 예상)")
    print(
        "공식 LM Studio API 문서에는 영상/MP4 입력 필드가 없습니다. "
        "아래 시도는 문서에 없는 형식을 보내는 확인용입니다."
    )
    model, _meta = resolve_model(args.model)
    print(f"모델: {model}")
    try:
        video = Path(args.video) if args.video else ensure_video()
    except (FileNotFoundError, RuntimeError) as exc:
        print(exc)
        return 1
    if not video.is_file():
        print(f"영상 파일이 없습니다: {video}")
        return 1
    print(f"영상: {video}  ({video.stat().st_size} bytes)")

    data_url = file_to_data_url(video)
    probes: list[dict] = []

    # Probe A: OpenAI-compat with an undocumented video_url part
    # (this shape appears in Qwen's *vLLM* examples, not in LM Studio docs).
    status, body, raw, elapsed = chat_completions(
        model,
        [
            {
                "role": "user",
                "content": [
                    openai_text_part(PROMPT),
                    {"type": "video_url", "video_url": {"url": data_url}},
                ],
            }
        ],
        max_tokens=128,
        timeout=180,
    )
    content = extract_openai_content(body)
    probes.append(
        {
            "name": "openai_video_url_data_url",
            "documented_in_lm_studio": False,
            "http_status": status,
            "elapsed_seconds": round(elapsed, 3),
            "content": content,
            "error_excerpt": excerpt(raw) if status != 200 or not content else None,
        }
    )
    print(f"\n[A] /v1/chat/completions + type=video_url (문서에 없음) → HTTP {status}  ({elapsed:.2f}s)")
    print(f"    {content if content else excerpt(raw, 400)}")

    # Probe B: OpenAI-compat, reuse image_url but point it at an MP4 data URL.
    # Official image formats are JPEG/PNG/WebP, so this should fail.
    status, body, raw, elapsed = chat_completions(
        model,
        [
            {
                "role": "user",
                "content": [
                    openai_text_part(PROMPT),
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        max_tokens=128,
        timeout=180,
    )
    content = extract_openai_content(body)
    probes.append(
        {
            "name": "openai_image_url_with_mp4",
            "documented_in_lm_studio": False,
            "note": "image_url is documented for images; MP4 is not a documented image format.",
            "http_status": status,
            "elapsed_seconds": round(elapsed, 3),
            "content": content,
            "error_excerpt": excerpt(raw) if status != 200 or not content else None,
        }
    )
    print(f"\n[B] /v1/chat/completions + image_url에 MP4 (이미지 형식 아님) → HTTP {status}  ({elapsed:.2f}s)")
    print(f"    {content if content else excerpt(raw, 400)}")

    # Probe C: native REST with an undocumented type=video.
    status, body, raw, elapsed = native_chat(
        model,
        [
            {"type": "video", "data_url": data_url},
            {"type": "text", "content": PROMPT},
        ],
        max_output_tokens=128,
        timeout=180,
    )
    content = extract_native_text(body)
    probes.append(
        {
            "name": "rest_type_video_data_url",
            "documented_in_lm_studio": False,
            "http_status": status,
            "elapsed_seconds": round(elapsed, 3),
            "content": content,
            "error_excerpt": excerpt(raw) if status != 200 or not content else None,
        }
    )
    print(f"\n[C] /api/v1/chat + type=video (문서에 없음) → HTTP {status}  ({elapsed:.2f}s)")
    print(f"    {content if content else excerpt(raw, 400)}")

    unexpected = [p for p in probes if p.get("content") and p.get("http_status") == 200]
    # "Documented behavior" passes when we successfully *ran the probe*.
    # Whether MP4 worked is recorded separately.
    result = {
        "check": "04_mp4_direct",
        "pass": True,  # the check ran; see mp4_accepted
        "expected_to_fail_per_lm_studio_docs": True,
        "mp4_accepted": bool(unexpected),
        "model": model,
        "video": str(video),
        "probes": probes,
        "notes": (
            "LM Studio 문서에는 MP4/video 입력 필드가 없습니다. "
            "mp4_accepted=true 이면 문서에 없는 경로가 실제로 동작한 것이니 RESULTS.md에 꼭 적어 주세요. "
            "거절(4xx/5xx) 또는 영상 내용을 설명하지 못한 응답은 문서와 일치하는 결과입니다."
        ),
    }
    path = write_result("04_mp4_direct", result)
    if unexpected:
        print("\n예상 밖: 서버가 영상 입력을 받아 텍스트를 돌려줬습니다. RESULTS.md에 적어 주세요.")
        print(f"결과: {verdict(True)} (검사 완료, MP4가 받아들여짐)")
    else:
        print("\n예상대로: 문서에 없는 MP4 직접 입력은 받아들여지지 않았습니다.")
        print("이 실패는 설치가 잘못된 것이 아닙니다. 다음 단계(프레임 추출)를 쓰면 됩니다.")
        print(f"결과: {verdict(True)} (검사 완료, MP4 직접 입력은 거절됨)")
    print(f"저장: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
