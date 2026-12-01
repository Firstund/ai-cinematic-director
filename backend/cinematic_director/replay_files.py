"""Copy a replay into the project workspace. The source is opened read-only."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable

from cinematic_director.errors import JobCancelled, UserFacingError

CHUNK = 1024 * 1024


def normalize_entered_path(value: str) -> str:
    """Strip the quotes Windows adds with 'Copy as path'."""
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1].strip()
    return text


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_readonly(
    src: Path,
    dst: Path,
    on_progress: Callable[[int], None] | None = None,
) -> str:
    """Stream src into dst and return the sha256 of the bytes written.

    src is only opened with mode ``rb``. If anything fails, dst (our file) is
    removed. src is never deleted or opened for writing.
    """
    if src.resolve() == dst.resolve():
        raise UserFacingError("원본 경로와 복사본 경로가 같습니다. 복사를 멈췄습니다.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    partial = dst.with_suffix(dst.suffix + ".partial")
    if partial.exists():
        partial.unlink()
    digest = hashlib.sha256()
    written = 0
    completed = False
    try:
        with src.open("rb") as source, partial.open("wb") as target:
            while True:
                chunk = source.read(CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
                target.write(chunk)
                written += len(chunk)
                if on_progress is not None:
                    on_progress(written)
        hexdigest = digest.hexdigest()
        if sha256_file(partial) != hexdigest:
            raise UserFacingError("복사본 검사가 실패했습니다. 원본은 바꾸지 않았고, 복사본은 지웠습니다.")
        source_again = sha256_file(src)
        if source_again != hexdigest:
            raise UserFacingError(
                "복사하는 동안 원본 파일이 바뀌었습니다. 원본은 수정하지 않았고, 받다만 복사본은 지웠습니다."
            )
        partial.replace(dst)
        completed = True
        return hexdigest
    except JobCancelled:
        raise
    finally:
        if not completed and partial.exists():
            partial.unlink()
