#!/usr/bin/env python3
"""Send two timestamped JPEGs to the LM Studio on this PC.

This uses the same JSON schema and request shape as the app. It does not
open a replay, and it does not say whether the model's description is good.
Phase 0 showed MP4 input is rejected, so this sends images only.

From the repository root, with the backend installed:

    python phase3/manual_analyze.py
    python phase3/manual_analyze.py --frames-dir path\\to\\frames
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from cinematic_director.analysis_schema import (  # noqa: E402
    ANALYSIS_SCHEMA_NAME,
    parse_json_object,
    response_format,
    validate_schema,
)
from cinematic_director.segment_fuse import BOUNDARY_SCHEMA  # noqa: E402
from cinematic_director.config import DEFAULT_LM_MODEL, load_settings  # noqa: E402
from cinematic_director.db import Database  # noqa: E402
from cinematic_director.lm_client import LmClient, LmRequestError, check_model  # noqa: E402
from cinematic_director.scene_analyze import SYSTEM_KO, _data_url  # noqa: E402

# 1x1 JPEG. Enough to prove the request path. Not a Minecraft frame.
TINY_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f0000010501010101010100000000000000000102030405060708090a0bffda00080001000100003f00fbffd9"
)


def main() -> int:
    parser = argparse.ArgumentParser(description="이 PC의 LM Studio로 분석 스키마를 한 번 부릅니다.")
    saved = _saved_lm_settings()
    parser.add_argument("--base-url", default=saved["base_url"])
    parser.add_argument(
        "--model",
        default=saved["model"],
        help="생략하면 앱에 저장한 모델 id를 씁니다.",
    )
    parser.add_argument("--api-key", default=saved["api_key"])
    parser.add_argument("--frames-dir", default=None, help="f_000000.jpg 같은 JPEG가 있는 폴더. 없으면 작은 시험 이미지를 만듭니다.")
    parser.add_argument("--boundary", action="store_true", help="장면 분석 대신, 이 시각이 장면 경계인지만 묻습니다.")
    parser.add_argument("--timeout", type=float, default=180.0)
    args = parser.parse_args()

    print("모델 목록을 확인합니다. 장면 품질은 여기서 판단하지 않습니다.")
    report = check_model(args.base_url, args.api_key, args.model, timeout=8)
    if not report.get("reachable"):
        print("LM Studio에 연결하지 못했습니다. Developer 서버가 켜져 있는지 확인하세요.")
        for note in report.get("notes") or []:
            print(f"- {note}")
        return 1
    resolved = report.get("resolved_model") or args.model
    if not report.get("model_listed") or not report.get("model_loaded"):
        print(f"모델 '{args.model}' 로 분석을 시작하지 못했습니다. 고른 id: {resolved}")
        for note in report.get("notes") or []:
            print(f"- {note}")
        return 1
    for note in report.get("notes") or []:
        if "골랐습니다" in note or "그것을 씁니다" in note:
            print(note)

    frames = _frames(Path(args.frames_dir) if args.frames_dir else None)
    schema_name = BOUNDARY_SCHEMA if args.boundary else ANALYSIS_SCHEMA_NAME
    print(f"이미지 {len(frames)}장을 보냅니다. MP4는 보내지 않습니다. 스키마: {schema_name}")
    content = [{"type": "text", "text": _boundary_prompt(frames) if args.boundary else _prompt(frames)}]
    for path, replay_ms, video_ms in frames:
        content.append(
            {
                "type": "text",
                "text": f"frame:{path.name} 영상 {video_ms}ms = 리플레이 {replay_ms}ms",
            }
        )
        content.append({"type": "image_url", "image_url": {"url": _data_url(path)}})
    print(f"요청에 쓰는 모델 id: {resolved}")
    client = LmClient(report["base_url"], args.api_key, resolved, timeout_s=args.timeout, transport_retries=1)
    try:
        raw = client.complete(
            [{"role": "system", "content": SYSTEM_KO}, {"role": "user", "content": content}],
            response_format=response_format(schema_name),
            temperature=0.2,
            max_tokens=400 if args.boundary else 1200,
        )
    except LmRequestError as exc:
        print(exc.message)
        return 1
    parsed, error = parse_json_object(raw)
    problems = [error] if parsed is None else validate_schema(schema_name, parsed)
    problems = [item for item in problems if item]
    out_dir = ROOT / "phase3" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"{stamp}.json"
    path.write_text(
        json.dumps(
            {
                "model": args.model,
                "baseUrl": report["base_url"],
                "schemaOk": not problems,
                "problems": problems,
                "parsed": parsed,
                "raw": raw[:8000],
                "note": "이 파일은 요청이 통과했는지만 보여 줍니다. 설명이 맞다는 뜻은 아닙니다.",
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"결과를 저장했습니다: {path}")
    if problems:
        print("스키마 검사를 통과하지 못했습니다.")
        for item in problems:
            print(f"- {item}")
        return 1
    summary = parsed.get("summary_ko") if isinstance(parsed, dict) else ""
    print("스키마 검사는 통과했습니다. 아래 문장이 실제 장면과 맞는지는 직접 봐 주세요.")
    print(summary)
    return 0


def _saved_lm_settings() -> dict[str, str]:
    """The same SQLite row the web app and the analysis job read."""
    fallback = {"base_url": "http://localhost:1234/v1", "model": DEFAULT_LM_MODEL, "api_key": ""}
    try:
        settings = load_settings()
        db = Database(settings.data_dir / "app.sqlite")
    except Exception:
        return fallback
    base_url = db.setting_get("lm_studio_base_url") or fallback["base_url"]
    model = db.setting_get("lm_studio_model") or fallback["model"]
    api_key = db.setting_get("lm_studio_api_key") or ""
    return {"base_url": base_url, "model": model, "api_key": api_key}


def _frames(folder: Path | None) -> list[tuple[Path, int, int]]:
    if folder is not None:
        files = sorted(folder.glob("*.jpg"))[:2]
        if not files:
            raise SystemExit("그 폴더에 JPEG가 없습니다.")
        return [(path, index * 500, index * 500) for index, path in enumerate(files)]
    folder = ROOT / "phase3" / "results" / "tiny-frames"
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for index, name in enumerate(("frame_a.jpg", "frame_b.jpg")):
        path = folder / name
        path.write_bytes(TINY_JPEG)
        paths.append((path, index * 500, index * 500))
    return paths


def _boundary_prompt(frames: list[tuple[Path, int, int]]) -> str:
    return (
        "이것은 경계 판단 시험입니다. 이미지는 아주 작은 시험 그림일 수 있습니다. "
        "없는 사건은 만들지 마세요. is_boundary, reason, label만 답하세요. "
        "확신이 없으면 is_boundary는 false, label은 unknown입니다.\n"
        f"프레임 수: {len(frames)}. 경계 후보는 500ms입니다."
    )


def _prompt(frames: list[tuple[Path, int, int]]) -> str:
    return (
        "이것은 연결 시험입니다. 이미지는 아주 작은 시험 그림일 수 있습니다. "
        "게임 기록은 다음과 같습니다. 없는 사건은 만들지 마세요.\n"
        "구간 0–1000 ms. 리드: 시험 uuid=00000000-0000-0000-0000-000000000001 entity=1 역할=recorder 이동=0칸\n"
        "피격, 사망, 블록 변경은 없습니다.\n"
        "start_ms는 0, end_ms는 1000, event_type은 explore 또는 unknown, "
        "boundary_suggestion.action은 keep, key_moments는 빈 배열로 두세요.\n"
        f"프레임 수: {len(frames)}"
    )


if __name__ == "__main__":
    raise SystemExit(main())
