"""Read ReplayMod metaData.json without renaming keys or filling in missing ones.

Field names and meanings come from ReplayStudio's ReplayMetaData at the commit
Phase 0 built against (a2e312635cd305d0dd57218b810c6088b59c18b0):

https://github.com/ReplayMod/ReplayStudio/blob/a2e312635cd305d0dd57218b810c6088b59c18b0/src/main/java/com/replaymod/replaystudio/replay/ReplayMetaData.java

Gson writes those Java field names. Phase 0's summary.json renamed some of them
(duration -> durationMs, mcversion -> mcVersion, protocol -> rawProtocol).
This module keeps the names that are in the file.

ReplayStudio can guess a protocol for fileFormatVersion < 10 from an internal
table, and fileFormat's comment says it defaults to MCPR. We do not apply
either default. A missing key stays missing.
"""

from __future__ import annotations

import json
import zipfile
from typing import Any

# Exact entry name used by ReplayStudio ZipReplayFile. Phase 0 README lists it.
METADATA_ENTRY = "metaData.json"
MAX_METADATA_BYTES = 2_000_000

# JSON types we will copy into `summary`. Anything else stays only in the raw object.
_STRING_KEYS = ("serverName", "customServerName", "mcversion", "fileFormat", "generator")
_INT_KEYS = ("duration", "date", "fileFormatVersion", "protocol", "selfId")


def interpret_metadata(value: Any) -> dict[str, Any]:
    """Split a parsed metaData.json value into a typed summary and warnings."""
    warnings: list[str] = []
    if not isinstance(value, dict):
        return {
            "summary": {},
            "warnings": ["metaData.json 이 JSON 객체가 아닙니다. 원문은 그대로 두었습니다."],
            "uninterpreted_keys": [],
            "invalid_keys": [],
        }

    summary: dict[str, Any] = {}
    invalid: list[str] = []

    if "singleplayer" in value:
        if isinstance(value["singleplayer"], bool):
            summary["singleplayer"] = value["singleplayer"]
        else:
            invalid.append("singleplayer")
            warnings.append("singleplayer 값이 true/false 가 아니라서 요약에서 뺐습니다.")

    for key in _STRING_KEYS:
        if key not in value:
            continue
        item = value[key]
        if isinstance(item, str):
            summary[key] = item
        elif item is None:
            warnings.append(f"{key} 값이 null 입니다. 없는 것과 같이 요약에서 뺐습니다.")
            invalid.append(key)
        else:
            invalid.append(key)
            warnings.append(f"{key} 값이 문자열이 아니라서 요약에서 뺐습니다.")

    for key in _INT_KEYS:
        if key not in value:
            continue
        number = _as_int(value[key])
        if number is None:
            invalid.append(key)
            warnings.append(f"{key} 값이 정수가 아니라서 요약에서 뺐습니다.")
        else:
            summary[key] = number

    if "players" in value:
        players = value["players"]
        if isinstance(players, list) and all(isinstance(item, str) for item in players):
            summary["players"] = list(players)
        else:
            invalid.append("players")
            warnings.append("players 값이 문자열 배열이 아니라서 요약에서 뺐습니다.")

    if "fileFormatVersion" in summary and "protocol" not in value:
        version = summary["fileFormatVersion"]
        if version >= 13:
            warnings.append(
                "fileFormatVersion 이 13 이상인데 protocol 키가 없습니다. "
                "ReplayStudio 주석에는 이 경우 protocol 이 필요하다고 되어 있습니다. "
                "추측한 프로토콜 번호는 넣지 않았습니다."
            )
        elif version < 10:
            warnings.append(
                "protocol 키가 없고 fileFormatVersion 이 10 미만입니다. "
                "ReplayStudio는 이 경우 형식 버전으로 프로토콜을 정하는 표를 쓰지만, "
                "이 프로그램은 그 표를 적용하지 않습니다."
            )

    known = {"singleplayer", *_STRING_KEYS, *_INT_KEYS, "players"}
    uninterpreted = sorted(key for key in value.keys() if key not in known)
    if uninterpreted:
        warnings.append(
            "알고 있는 키가 아닌 항목이 있습니다. 의미는 정하지 않았고, 원문에만 남겨 두었습니다: "
            + ", ".join(uninterpreted)
        )
    return {
        "summary": summary,
        "warnings": warnings,
        "uninterpreted_keys": uninterpreted,
        "invalid_keys": invalid,
    }


def read_metadata_entry(zf: zipfile.ZipFile) -> dict[str, Any]:
    """Read metaData.json from an already-open zip of the copy, never the original."""
    names = zf.namelist()
    if METADATA_ENTRY not in names:
        folded = [name for name in names if name.lower() == METADATA_ENTRY.lower()]
        warning = None
        if folded:
            warning = (
                f"ZIP 안에 {folded[0]} 이 있지만, ReplayStudio가 읽는 이름인 "
                f"{METADATA_ENTRY} 이 아니라서 읽지 않았습니다."
            )
        return {
            "metadata_present": False,
            "metadata": None,
            "metadata_error": None,
            "summary": {},
            "warnings": [warning] if warning else [],
            "uninterpreted_keys": [],
            "invalid_keys": [],
        }

    info = zf.getinfo(METADATA_ENTRY)
    if info.file_size > MAX_METADATA_BYTES:
        return {
            "metadata_present": True,
            "metadata": None,
            "metadata_error": (
                f"{METADATA_ENTRY} 이 너무 큽니다 ({info.file_size}바이트). "
                "손상되었거나 다른 파일일 수 있어 읽지 않았습니다."
            ),
            "summary": {},
            "warnings": [],
            "uninterpreted_keys": [],
            "invalid_keys": [],
        }
    raw = zf.read(METADATA_ENTRY)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {
            "metadata_present": True,
            "metadata": None,
            "metadata_error": f"{METADATA_ENTRY} 이 UTF-8 이 아닙니다.",
            "summary": {},
            "warnings": [],
            "uninterpreted_keys": [],
            "invalid_keys": [],
        }
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        return {
            "metadata_present": True,
            "metadata": None,
            "metadata_error": f"{METADATA_ENTRY} 이 JSON 이 아닙니다 ({exc.msg}).",
            "summary": {},
            "warnings": [],
            "uninterpreted_keys": [],
            "invalid_keys": [],
        }
    interpreted = interpret_metadata(parsed)
    return {
        "metadata_present": True,
        "metadata": parsed,
        "metadata_error": interpreted["warnings"][0] if not isinstance(parsed, dict) else None,
        "summary": interpreted["summary"],
        "warnings": interpreted["warnings"],
        "uninterpreted_keys": interpreted["uninterpreted_keys"],
        "invalid_keys": interpreted["invalid_keys"],
    }


def _as_int(value: Any) -> int | None:
    # bool is a subclass of int. A JSON true must not become a duration.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    return int(value)
