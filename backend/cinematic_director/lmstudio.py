"""LM Studio connection check.

Only fields documented by LM Studio, and already read by phase0/lmstudio/scripts,
are copied into the report. Extra JSON keys are ignored.

- GET {base}/models
  https://lmstudio.ai/docs/developer/openai-compat/models
  Phase 0 uses the ``data`` array and each item's ``id``.
- GET {server}/api/v1/models
  https://lmstudio.ai/docs/developer/rest/list
  Phase 0 reads key, display_name, format, quantization.name, capabilities.vision,
  max_context_length, loaded_instances, and loaded_instances[].config.context_length.

VRAM is not in either response. This module does not invent it.
MP4 input is not attempted: Phase 0 showed every video route is rejected.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import httpx

from cinematic_director.config import DEFAULT_LM_API_KEY_PLACEHOLDER, DEFAULT_LM_BASE_URL
from cinematic_director.errors import UserFacingError


def normalize_base_url(url: str) -> str:
    raw = url.strip().rstrip("/")
    if not raw:
        raise UserFacingError("LM Studio 주소를 입력해 주세요.")
    if not raw.lower().startswith(("http://", "https://")):
        raise UserFacingError("주소는 http:// 또는 https:// 로 시작해야 합니다. 예: http://localhost:1234/v1")
    if any(char.isspace() for char in raw):
        raise UserFacingError("주소에 공백이 있습니다.")
    parsed = urlparse(raw)
    if parsed.username or parsed.password:
        raise UserFacingError("주소에 아이디나 비밀번호를 넣지 마세요. 토큰은 따로 입력합니다.")
    if not parsed.hostname:
        raise UserFacingError("주소에서 서버 이름을 읽지 못했습니다.")
    lowered = raw.lower()
    if lowered.endswith(("/models", "/chat/completions", "/api/v1/models", "/api/v1/chat")):
        raise UserFacingError("주소는 /v1 에서 끝나야 합니다. 예: http://localhost:1234/v1")
    if not lowered.endswith("/v1"):
        raw = raw + "/v1"
    return raw


def bearer_token(stored: str | None) -> str:
    value = (stored or "").strip()
    if not value or value == DEFAULT_LM_API_KEY_PLACEHOLDER:
        return DEFAULT_LM_API_KEY_PLACEHOLDER
    return value


def api_key_mode(stored: str | None) -> str:
    value = (stored or "").strip()
    if not value or value == DEFAULT_LM_API_KEY_PLACEHOLDER:
        return "default_placeholder"
    return "custom"


def server_root(base_url: str) -> str:
    """http://localhost:1234 from http://localhost:1234/v1. Same rule as Phase 0."""
    if base_url.endswith("/v1"):
        return base_url[: -len("/v1")]
    return base_url


def check_connection(base_url: str, api_key: str | None, timeout: float = 5.0) -> dict[str, Any]:
    notes: list[str] = []
    try:
        canonical = normalize_base_url(base_url or DEFAULT_LM_BASE_URL)
    except UserFacingError as exc:
        return _empty(base_url, reachable=False, notes=[exc.message])
    if canonical != (base_url or "").strip().rstrip("/"):
        notes.append(f"주소를 {canonical} 로 맞춰 확인했습니다.")

    token = bearer_token(api_key)
    headers = {"Authorization": f"Bearer {token}"}
    openai_url = f"{canonical}/models"
    native_url = f"{server_root(canonical)}/api/v1/models"
    timeout_cfg = httpx.Timeout(timeout, connect=min(3.0, timeout))

    openai = _get(openai_url, headers, timeout_cfg, token)
    native = _get(native_url, headers, timeout_cfg, token)

    openai_report = _openai_report(openai_url, openai)
    native_report = _native_report(native_url, native)

    reachable = openai["kind"] == "http" or native["kind"] == "http"
    auth_failed = _auth_failed(openai) or _auth_failed(native)
    if auth_failed:
        notes.append(
            "서버가 인증을 거절했습니다 (HTTP 401 또는 403). "
            "LM Studio에서 Require Authentication 을 켰다면 그 토큰을 입력하세요. "
            "끄신 상태라면 토큰 칸을 비우면 됩니다."
        )
    if not reachable:
        notes.append(
            "LM Studio 서버에 연결하지 못했습니다. LM Studio를 켜고, 왼쪽 Developer 탭에서 "
            "서버를 시작한 뒤 다시 확인하세요. 기본 주소는 http://localhost:1234/v1 입니다."
        )
    elif not native_report["ok"]:
        notes.append(
            "GET /api/v1/models 를 읽지 못했습니다. 비전 지원과 로드된 컨텍스트 길이는 "
            "이 주소의 응답에만 있으므로, 지금은 '알 수 없음'으로 둡니다."
        )

    selected = _select_vision(native_report["models"])
    vision_loaded: bool | None
    if not native_report["ok"]:
        vision_loaded = None
    else:
        vision_loaded = selected is not None
        if not vision_loaded:
            notes.append(
                "메모리에 올라간 비전 모델이 없습니다. LM Studio에서 Qwen3-VL 을 로드한 뒤 다시 확인하세요. "
                "Phase 0에서 확인한 모델 id 예시는 qwen/qwen3-vl 입니다. 다른 비전 모델이 로드되어 있어도 표시합니다."
            )

    context_length = None
    context_exposed = False
    selected_key = None
    if selected is not None:
        selected_key = selected["key"]
        context_exposed = bool(selected["context_length_exposed"])
        context_length = selected["loaded_context_length"]
        if not context_exposed:
            notes.append(
                "비전 모델은 로드되어 있지만, loaded_instances[].config.context_length 가 "
                "응답에 없어 컨텍스트 길이를 적지 않았습니다."
            )

    return {
        "reachable": reachable,
        "auth_ok": (not auth_failed) if reachable else None,
        "base_url": canonical,
        "api_key_mode": api_key_mode(api_key),
        "openai_models": openai_report,
        "native_models": native_report,
        "vision_model_loaded": vision_loaded,
        "selected_vision_model": selected_key,
        "loaded_context_length": context_length,
        "context_length_exposed": context_exposed,
        "notes": notes,
    }


def _empty(base_url: str, reachable: bool, notes: list[str]) -> dict[str, Any]:
    return {
        "reachable": reachable,
        "auth_ok": None,
        "base_url": base_url,
        "api_key_mode": "default_placeholder",
        "openai_models": {
            "url": "",
            "http_status": None,
            "ok": False,
            "ids": [],
            "error": None,
        },
        "native_models": {
            "url": "",
            "http_status": None,
            "ok": False,
            "models": [],
            "error": None,
        },
        "vision_model_loaded": None,
        "selected_vision_model": None,
        "loaded_context_length": None,
        "context_length_exposed": False,
        "notes": notes,
    }


def _get(url: str, headers: dict[str, str], timeout: httpx.Timeout, token: str) -> dict[str, Any]:
    try:
        response = httpx.get(url, headers=headers, timeout=timeout)
    except httpx.HTTPError as exc:
        return {"kind": "error", "error": _redact(str(exc), token), "status": None, "body": None}
    body: Any
    try:
        body = response.json()
    except ValueError:
        body = None
        text = _redact(response.text, token)[:300]
        return {
            "kind": "http",
            "status": response.status_code,
            "body": None,
            "error": f"JSON 이 아닌 응답입니다. {text}" if text else "JSON 이 아닌 응답입니다.",
        }
    return {"kind": "http", "status": response.status_code, "body": body, "error": None}


def _auth_failed(result: dict[str, Any]) -> bool:
    return result.get("kind") == "http" and result.get("status") in (401, 403)


def _openai_report(url: str, result: dict[str, Any]) -> dict[str, Any]:
    report: dict[str, Any] = {
        "url": url,
        "http_status": result.get("status"),
        "ok": False,
        "ids": [],
        "error": result.get("error"),
    }
    if result.get("kind") != "http" or result.get("status") != 200:
        if report["error"] is None and result.get("status") is not None:
            report["error"] = f"HTTP {result.get('status')}"
        return report
    body = result.get("body")
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        report["error"] = "응답에 data 배열이 없습니다. 모델 id 는 적지 않았습니다."
        return report
    ids: list[str] = []
    for item in body["data"]:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            ids.append(item["id"])
    report["ok"] = True
    report["ids"] = ids
    report["error"] = None
    return report


def _native_report(url: str, result: dict[str, Any]) -> dict[str, Any]:
    report: dict[str, Any] = {
        "url": url,
        "http_status": result.get("status"),
        "ok": False,
        "models": [],
        "error": result.get("error"),
    }
    if result.get("kind") != "http" or result.get("status") != 200:
        if report["error"] is None and result.get("status") is not None:
            report["error"] = f"HTTP {result.get('status')}"
        return report
    body = result.get("body")
    if not isinstance(body, dict) or not isinstance(body.get("models"), list):
        report["error"] = "응답에 models 배열이 없습니다."
        return report
    models = []
    for item in body["models"]:
        if isinstance(item, dict):
            models.append(_summarize_model(item))
    report["ok"] = True
    report["models"] = models
    report["error"] = None
    return report


def _summarize_model(item: dict[str, Any]) -> dict[str, Any]:
    caps = item.get("capabilities") if isinstance(item.get("capabilities"), dict) else None
    vision = caps.get("vision") if isinstance(caps, dict) else None
    if vision is not None and not isinstance(vision, bool):
        vision = None
    quantization = item.get("quantization")
    quant_name = None
    if isinstance(quantization, dict) and isinstance(quantization.get("name"), str):
        quant_name = quantization["name"]
    loaded_raw = item.get("loaded_instances")
    loaded_list = loaded_raw if isinstance(loaded_raw, list) else []
    context_length, exposed = _loaded_context(loaded_list)
    max_context = item.get("max_context_length")
    if isinstance(max_context, bool) or not isinstance(max_context, int):
        max_context = None
    key = item.get("key") if isinstance(item.get("key"), str) else None
    display = item.get("display_name") if isinstance(item.get("display_name"), str) else None
    model_type = item.get("type") if isinstance(item.get("type"), str) else None
    fmt = item.get("format") if isinstance(item.get("format"), str) else None
    return {
        "key": key,
        "display_name": display,
        "type": model_type,
        "format": fmt,
        "quantization_name": quant_name,
        "vision": vision,
        "loaded": len(loaded_list) > 0,
        "loaded_context_length": context_length,
        "context_length_exposed": exposed,
        "max_context_length": max_context,
    }


def _loaded_context(instances: list[Any]) -> tuple[int | None, bool]:
    """Use the first loaded instance that actually includes config.context_length."""
    for instance in instances:
        if not isinstance(instance, dict):
            continue
        config = instance.get("config")
        if not isinstance(config, dict) or "context_length" not in config:
            continue
        value = config.get("context_length")
        if isinstance(value, bool) or not isinstance(value, int):
            return None, False
        return value, True
    if instances:
        return None, False
    return None, False


def _select_vision(models: list[dict[str, Any]]) -> dict[str, Any] | None:
    for model in models:
        if model.get("vision") is True and model.get("loaded") is True:
            return model
    return None


def _redact(text: str, token: str) -> str:
    if token and token != DEFAULT_LM_API_KEY_PLACEHOLDER and token in text:
        text = text.replace(token, "••••")
    return text
