#!/usr/bin/env python3
"""Create tiny PNG stills and a short MP4 for Phase 0 tests.

Images are written with the standard library only.
The MP4 is generated with FFmpeg if it is on PATH (required for scripts 04 and 06).
"""

from __future__ import annotations

import argparse
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

# Allow running as a script from any cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import FRAMES_DIR, SAMPLES_DIR, eprint  # noqa: E402


def _png(width: int, height: int, rgb_rows: list[bytes]) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    header = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    raw = b"".join(b"\x00" + row for row in rgb_rows)
    body = chunk(b"IDAT", zlib.compress(raw, 9))
    end = chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + header + body + end


def solid_png(path: Path, color: tuple[int, int, int], width: int = 320, height: int = 180, bar: tuple[int, int, int] | None = None) -> None:
    r, g, b = color
    rows: list[bytes] = []
    for y in range(height):
        row = bytearray()
        for x in range(width):
            if bar and (height // 3) <= y < (2 * height // 3):
                cr, cg, cb = bar
            else:
                cr, cg, cb = r, g, b
            # Simple left-to-right stripe so the two stills are visually distinct.
            if x < 24:
                cr, cg, cb = 255, 255, 255
            row.extend((cr, cg, cb))
        rows.append(bytes(row))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_png(width, height, rows))


def find_ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def make_mp4(path: Path, seconds: int = 4, fps: int = 2) -> None:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise FileNotFoundError(
            "FFmpeg를 찾지 못했습니다. Windows에서는 https://ffmpeg.org/download.html 에서 설치하고, "
            "설치 후 터미널을 다시 연 다음 `ffmpeg -version` 이 되는지 확인해 주세요."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    # Color changes every second: red, green, blue, yellow. No drawtext filter
    # (that needs a font file). The frames script stamps timestamps itself.
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        (
            "color=c=red:s=320x180:d=1,format=yuv420p[r];"
            "color=c=green:s=320x180:d=1,format=yuv420p[g];"
            "color=c=blue:s=320x180:d=1,format=yuv420p[b];"
            "color=c=yellow:s=320x180:d=1,format=yuv420p[y];"
            "[r][g][b][y]concat=n=4:v=1:a=0"
        ),
        "-t",
        str(seconds),
        "-r",
        str(fps),
        "-pix_fmt",
        "yuv420p",
        "-an",
        str(path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg가 샘플 MP4를 만들지 못했습니다.\n{result.stderr[-2000:]}")


def extract_frames(video: Path, out_dir: Path, fps: float) -> list[tuple[Path, str]]:
    """Extract frames at N fps and return (path, timestamp) pairs.

    Timestamp format matches the project spec: 00:00:00.000
    """
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise FileNotFoundError("FFmpeg를 찾지 못했습니다. 설치 후 다시 실행해 주세요.")
    if out_dir.exists():
        for old in out_dir.glob("frame_*.png"):
            old.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(out_dir / "frame_%03d.png")
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(video),
        "-vf",
        f"fps={fps}",
        pattern,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"프레임 추출에 실패했습니다.\n{result.stderr[-2000:]}")

    frames = sorted(out_dir.glob("frame_*.png"))
    labeled: list[tuple[Path, str]] = []
    for index, frame in enumerate(frames):
        total_ms = int(round((index / fps) * 1000))
        hours, rem = divmod(total_ms, 3_600_000)
        minutes, rem = divmod(rem, 60_000)
        seconds, ms = divmod(rem, 1000)
        stamp = f"{hours:02d}:{minutes:02d}:{seconds:02d}.{ms:03d}"
        labeled.append((frame, stamp))
    return labeled


def create_samples(*, skip_video: bool = False) -> int:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    images = {
        "red": (220, 40, 40),
        "green": (40, 180, 60),
        "blue": (40, 80, 220),
    }
    for name, color in images.items():
        path = SAMPLES_DIR / f"{name}.png"
        solid_png(path, color)
        print(f"이미지 생성: {path}")

    if skip_video:
        return 0
    video = SAMPLES_DIR / "sample.mp4"
    try:
        make_mp4(video)
        print(f"영상 생성: {video}")
    except (FileNotFoundError, RuntimeError) as exc:
        eprint(str(exc))
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 0 테스트용 작은 이미지와 MP4를 만듭니다.")
    parser.add_argument("--skip-video", action="store_true", help="MP4는 만들지 않습니다.")
    args = parser.parse_args()
    return create_samples(skip_video=args.skip_video)


if __name__ == "__main__":
    raise SystemExit(main())
