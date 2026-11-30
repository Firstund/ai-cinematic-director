#!/usr/bin/env python3
"""Run the Phase 0 LM Studio checks in the documented order and write a summary."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import RESULTS_DIR, print_header, write_result  # noqa: E402
from make_samples import create_samples  # noqa: E402

SCRIPTS = [
    "01_list_models.py",
    "02_single_image.py",
    "03_multi_image.py",
    "04_mp4_direct.py",
    "05_structured_json.py",
    "06_frames_timeline.py",
]


def run_script(name: str, extra: list[str]) -> dict:
    path = Path(__file__).resolve().parent / name
    started = time.perf_counter()
    proc = subprocess.run([sys.executable, str(path), *extra], cwd=str(path.parent.parent))
    elapsed = time.perf_counter() - started
    result_name = name.replace(".py", "")
    result_path = RESULTS_DIR / f"{result_name}.json"
    detail = None
    if result_path.is_file():
        try:
            detail = json.loads(result_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            detail = None
    return {
        "script": name,
        "exit_code": proc.returncode,
        "elapsed_seconds": round(elapsed, 3),
        "pass": bool(detail.get("pass")) if isinstance(detail, dict) and "pass" in detail else proc.returncode == 0,
        "mp4_accepted": detail.get("mp4_accepted") if isinstance(detail, dict) else None,
        "result_file": str(result_path) if result_path.is_file() else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 0 LM Studio 테스트를 순서대로 실행합니다.")
    parser.add_argument("--model", default=None, help="모든 테스트에 사용할 모델 id")
    parser.add_argument("--video", default=None, help="04/06에서 쓸 MP4 경로")
    parser.add_argument("--fps", type=float, default=2.0, help="06 프레임 추출 fps")
    parser.add_argument("--skip-mp4-probe", action="store_true", help="04 MP4 직접 입력 확인을 건너뜁니다.")
    args = parser.parse_args()

    print_header("샘플 파일 준비")
    sample_code = create_samples()
    if sample_code != 0:
        print("샘플 MP4를 만들지 못했습니다. 04와 06은 FFmpeg가 필요합니다.")

    rows = []
    for name in SCRIPTS:
        if name == "04_mp4_direct.py" and args.skip_mp4_probe:
            print("04를 건너뜁니다.")
            continue
        extra: list[str] = []
        if args.model:
            extra += ["--model", args.model]
        if name in {"04_mp4_direct.py", "06_frames_timeline.py"} and args.video:
            extra += ["--video", args.video]
        if name == "06_frames_timeline.py":
            extra += ["--fps", str(args.fps)]
        print(f"\n>>>>>>>>>> {name}")
        rows.append(run_script(name, extra))

    summary = {
        "check": "run_all",
        "pass": all(r["pass"] for r in rows),
        "steps": rows,
        "next": "phase0/lmstudio/RESULTS.md 를 열어 각 칸을 채운 뒤 보내 주세요.",
    }
    path = write_result("run_all", summary)
    print("\n=== 전체 요약 ===")
    for row in rows:
        mark = "통과" if row["pass"] else "실패"
        extra = ""
        if row["script"] == "04_mp4_direct.py" and row.get("mp4_accepted"):
            extra = " (예상 밖: MP4가 받아들여짐)"
        print(f"  {row['script']}: {mark}  ({row['elapsed_seconds']}s){extra}")
    print(f"\n요약 파일: {path}")
    print("이제 RESULTS.md를 채워 주세요. 작업 관리자에서 본 GPU 전용 메모리도 꼭 적으세요.")
    return 0 if summary["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
