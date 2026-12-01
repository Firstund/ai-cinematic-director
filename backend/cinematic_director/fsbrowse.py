"""Read-only directory listing so the local UI can pick a .mcpr path.

The server binds to loopback. This does not read file contents and does not write.
"""

from __future__ import annotations

import os
from pathlib import Path

from cinematic_director.errors import UserFacingError


def roots() -> list[str]:
    if os.name == "nt":
        found = []
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            path = Path(f"{letter}:\\")
            if path.exists():
                found.append(str(path))
        return found
    home = str(Path.home())
    if home == "/":
        return ["/"]
    return [home, "/"]


def default_directory() -> Path:
    home = Path.home()
    if home.is_dir():
        return home
    return Path.cwd()


def list_directory(raw: str | None, limit: int = 2000) -> dict:
    if raw:
        path = Path(raw).expanduser()
    else:
        path = default_directory()
    try:
        resolved = path.resolve()
    except OSError as exc:
        raise UserFacingError(f"이 경로를 열 수 없습니다: {exc}") from exc
    if not resolved.exists():
        raise UserFacingError("그 폴더를 찾지 못했습니다.")
    if not resolved.is_dir():
        raise UserFacingError("폴더가 아닙니다. 리플레이 파일이 들어 있는 폴더를 여세요.")
    try:
        children = list(resolved.iterdir())
    except OSError as exc:
        raise UserFacingError(f"이 폴더를 읽을 수 없습니다: {exc}") from exc

    dirs: list[dict[str, str]] = []
    replays: list[dict[str, str]] = []
    for child in children:
        # Dotfolders are not where a replay is chosen from, and they clutter the list.
        if child.name.startswith("."):
            continue
        try:
            if child.is_dir():
                dirs.append({"name": child.name, "path": str(child), "kind": "dir"})
            elif child.is_file() and child.suffix.lower() == ".mcpr":
                replays.append({"name": child.name, "path": str(child), "kind": "mcpr"})
        except OSError:
            continue
    dirs.sort(key=lambda item: item["name"].casefold())
    replays.sort(key=lambda item: item["name"].casefold())
    entries = dirs + replays
    truncated = len(entries) > limit
    parent = None if resolved.parent == resolved else str(resolved.parent)
    return {
        "path": str(resolved),
        "parent": parent,
        "roots": roots(),
        "entries": entries[:limit],
        "truncated": truncated,
    }
