"""JSON Schemas for Qwen scene analysis.

The files under schemas/ are the contract. Responses are checked with
jsonschema. A response that fails is not rewritten.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import jsonschema
from jsonschema import Draft7Validator

SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"
ANALYSIS_SCHEMA_NAME = "scene_analysis"
OBSERVATION_SCHEMA_NAME = "chunk_observation"
SCHEMA_VERSION = 1

_FENCE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL)


def schema_path(name: str) -> Path:
    return SCHEMA_DIR / f"{name}.schema.json"


@lru_cache(maxsize=4)
def load_schema(name: str) -> dict[str, Any]:
    path = schema_path(name)
    return json.loads(path.read_text(encoding="utf-8"))


def wire_schema(name: str) -> dict[str, Any]:
    """Schema sent to LM Studio. Drop draft keywords the Phase 0 request did not use."""
    raw = load_schema(name)
    return {key: value for key, value in raw.items() if key not in {"$schema", "$id", "title"}}


def response_format(name: str) -> dict[str, Any]:
    """Same shape as Phase 0 script 05, which LM Studio 0.4.29 accepted.

    https://lmstudio.ai/docs/developer/openai-compat/structured-output
    The documented curl example sets strict to the string \"true\".
    """
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "strict": "true",
            "schema": wire_schema(name),
        },
    }


def schema_digest() -> str:
    import hashlib

    blob = schema_path(ANALYSIS_SCHEMA_NAME).read_bytes() + schema_path(OBSERVATION_SCHEMA_NAME).read_bytes()
    return hashlib.sha256(blob).hexdigest()[:16]


def parse_json_object(text: str | None) -> tuple[dict[str, Any] | None, str | None]:
    if not text or not text.strip():
        return None, "응답이 비어 있습니다."
    stripped = text.strip()
    parsed, error = _loads_object(stripped)
    if parsed is not None:
        return parsed, None
    fenced = _FENCE.search(stripped)
    if fenced:
        parsed, error = _loads_object(fenced.group(1))
        if parsed is not None:
            return parsed, None
    start, end = stripped.find("{"), stripped.rfind("}")
    if start != -1 and end > start:
        parsed, sliced = _loads_object(stripped[start : end + 1])
        if parsed is not None:
            return parsed, None
        error = sliced or error
    return None, error or "JSON 객체를 찾지 못했습니다."


def validate_schema(name: str, document: dict[str, Any]) -> list[str]:
    validator = Draft7Validator(load_schema(name))
    errors = sorted(validator.iter_errors(document), key=lambda item: list(item.path))
    messages: list[str] = []
    for error in errors[:12]:
        where = ".".join(str(part) for part in error.path) or "(root)"
        messages.append(f"{where}: {error.message}")
    return messages


def _loads_object(text: str) -> tuple[dict[str, Any] | None, str | None]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"JSON 파싱 실패: {exc.msg}"
    if not isinstance(value, dict):
        return None, "최상위가 객체가 아닙니다."
    return value, None


# Imported so a missing dependency fails at startup rather than mid-request.
_ = jsonschema
