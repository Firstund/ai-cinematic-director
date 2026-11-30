#!/usr/bin/env python3
"""Shared helpers for the Phase 0 LM Studio verification scripts.

Only uses fields documented at https://lmstudio.ai/docs/developer/ .
Do not treat undocumented JSON keys as required.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_BASE_URL = "http://localhost:1234/v1"
DEFAULT_API_KEY = "lm-studio"  # placeholder used in official OpenAI-compat examples

KIT_ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = KIT_ROOT / "samples"
RESULTS_DIR = KIT_ROOT / "results"
FRAMES_DIR = SAMPLES_DIR / "frames"


def kit_paths() -> dict[str, Path]:
    return {
        "kit_root": KIT_ROOT,
        "samples": SAMPLES_DIR,
        "results": RESULTS_DIR,
        "frames": FRAMES_DIR,
    }


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def load_env() -> dict[str, str]:
    """Read optional phase0/lmstudio/.env (KEY=VALUE lines). Existing OS env wins."""
    env_path = KIT_ROOT / ".env"
    if env_path.is_file():
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)
    return dict(os.environ)


def base_url() -> str:
    load_env()
    url = os.environ.get("LM_STUDIO_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    return url


def server_root() -> str:
    """http://localhost:1234 from http://localhost:1234/v1 ."""
    url = base_url()
    if url.endswith("/v1"):
        return url[: -len("/v1")]
    return url


def api_key() -> str:
    load_env()
    return os.environ.get("LM_STUDIO_API_KEY", DEFAULT_API_KEY)


def requested_model() -> str | None:
    load_env()
    value = os.environ.get("LM_STUDIO_MODEL", "").strip()
    return value or None


def request_headers() -> dict[str, str]:
    # Official examples send Authorization even when auth is off, with api_key="lm-studio".
    # If the user enabled "Require Authentication", set LM_STUDIO_API_KEY to their token.
    # https://lmstudio.ai/docs/developer/core/authentication
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key()}",
    }


def http_json(
    method: str,
    url: str,
    body: dict | None = None,
    timeout: float = 300.0,
) -> tuple[int, dict | list | str, str, float]:
    """Return (status, parsed_or_text, raw_text, elapsed_seconds).

    Never raises for HTTP 4xx/5xx. Connection errors still raise.
    """
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=request_headers(), method=method)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        status = exc.code
    except urllib.error.URLError as exc:
        elapsed = time.perf_counter() - started
        raise ConnectionError(
            f"LM Studio 서버에 연결하지 못했습니다 ({url}). "
            f"Developer 탭에서 Start server를 켜거나 `lms server start`를 실행해 주세요. "
            f"자세한 이유: {exc}"
        ) from exc
    elapsed = time.perf_counter() - started
    parsed: dict | list | str
    try:
        parsed = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        parsed = raw
    return status, parsed, raw, elapsed


def mime_for_path(path: Path) -> str:
    suffix = path.suffix.lower()
    # Official SDK docs: JPEG, PNG, and WebP.
    # https://lmstudio.ai/docs/python/llm-prediction/image-input
    mapping = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".mp4": "video/mp4",
        ".json": "application/json",
    }
    return mapping.get(suffix, "application/octet-stream")


def file_to_data_url(path: Path) -> str:
    blob = path.read_bytes()
    b64 = base64.b64encode(blob).decode("ascii")
    return f"data:{mime_for_path(path)};base64,{b64}"


def openai_image_part(path: Path) -> dict:
    """OpenAI-style image_url part. LM Studio documents Chat Completions as supporting text and images:
    https://lmstudio.ai/docs/developer/openai-compat
    Official Python/TS SDK docs show JPEG/PNG/WebP and data-URL style image input.
    """
    return {
        "type": "image_url",
        "image_url": {"url": file_to_data_url(path)},
    }


def openai_text_part(text: str) -> dict:
    return {"type": "text", "text": text}


def native_image_part(path: Path) -> dict:
    """LM Studio REST API image input.
    https://lmstudio.ai/docs/developer/rest/chat  (type=image, data_url)
    """
    return {"type": "image", "data_url": file_to_data_url(path)}


def extract_openai_content(payload: dict | list | str) -> str | None:
    if not isinstance(payload, dict):
        return None
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if isinstance(message, dict):
            content = message.get("content")
            if isinstance(content, str):
                return content
    return None


def extract_native_text(payload: dict | list | str) -> str | None:
    if not isinstance(payload, dict):
        return None
    output = payload.get("output")
    if not isinstance(output, list):
        return None
    parts: list[str] = []
    for item in output:
        if isinstance(item, dict) and item.get("type") == "message":
            content = item.get("content")
            if isinstance(content, str):
                parts.append(content)
    return "\n".join(parts) if parts else None


def extract_native_stats(payload: dict | list | str) -> dict | None:
    # Documented at https://lmstudio.ai/docs/developer/rest/chat
    # fields: input_tokens, total_output_tokens, reasoning_output_tokens,
    # tokens_per_second, time_to_first_token_seconds, model_load_time_seconds (optional)
    if isinstance(payload, dict) and isinstance(payload.get("stats"), dict):
        return payload["stats"]
    return None


def usage_snapshot(payload: dict | list | str) -> dict | None:
    """Record OpenAI-compat `usage` as-is if present. Do not assume extra fields."""
    if isinstance(payload, dict) and isinstance(payload.get("usage"), dict):
        return payload["usage"]
    return None


def pick_model(prefer_loaded: bool = True) -> tuple[str, dict]:
    """Choose a model id.

    Preference: LM_STUDIO_MODEL env, else a loaded vision LLM from /api/v1/models,
    else any vision LLM, else the first /v1/models id.
    """
    forced = requested_model()
    status, native, raw, _ = http_json("GET", f"{server_root()}/api/v1/models", timeout=30)
    native_ok = status == 200 and isinstance(native, dict)
    models = native.get("models") if native_ok else []
    if not isinstance(models, list):
        models = []

    def summarize(item: dict) -> dict:
        loaded = item.get("loaded_instances") if isinstance(item.get("loaded_instances"), list) else []
        caps = item.get("capabilities") if isinstance(item.get("capabilities"), dict) else {}
        cfg = loaded[0].get("config") if loaded and isinstance(loaded[0], dict) else {}
        return {
            "key": item.get("key"),
            "display_name": item.get("display_name"),
            "format": item.get("format"),
            "architecture": item.get("architecture"),
            "quantization": item.get("quantization"),
            "params_string": item.get("params_string"),
            "size_bytes": item.get("size_bytes"),
            "max_context_length": item.get("max_context_length"),
            "loaded": bool(loaded),
            "loaded_context_length": cfg.get("context_length") if isinstance(cfg, dict) else None,
            "flash_attention": cfg.get("flash_attention") if isinstance(cfg, dict) else None,
            "offload_kv_cache_to_gpu": cfg.get("offload_kv_cache_to_gpu") if isinstance(cfg, dict) else None,
            "vision": caps.get("vision"),
            "raw": item,
        }

    summaries = [summarize(m) for m in models if isinstance(m, dict)]

    if forced:
        match = next((s for s in summaries if s.get("key") == forced), None)
        return forced, {"source": "env", "info": match, "catalog": summaries, "native_status": status}

    vision_loaded = [s for s in summaries if s.get("vision") and s.get("loaded")]
    vision_any = [s for s in summaries if s.get("vision")]
    if prefer_loaded and vision_loaded:
        return str(vision_loaded[0]["key"]), {
            "source": "api_v1_loaded_vision",
            "info": vision_loaded[0],
            "catalog": summaries,
            "native_status": status,
        }
    if vision_any:
        return str(vision_any[0]["key"]), {
            "source": "api_v1_vision",
            "info": vision_any[0],
            "catalog": summaries,
            "native_status": status,
        }

    status2, openai_models, _, _ = http_json("GET", f"{base_url()}/models", timeout=30)
    data = openai_models.get("data") if isinstance(openai_models, dict) else None
    if status2 == 200 and isinstance(data, list) and data:
        mid = data[0].get("id") if isinstance(data[0], dict) else None
        if mid:
            return str(mid), {
                "source": "v1_models",
                "info": data[0],
                "catalog": summaries,
                "native_status": status,
                "openai_status": status2,
            }

    raise RuntimeError(
        "사용할 모델을 찾지 못했습니다. LM Studio에서 Qwen3-VL 모델을 받은 뒤 로드하고, "
        "서버를 켠 다음 다시 실행해 주세요. 모델 이름을 지정하려면 "
        "환경 변수 LM_STUDIO_MODEL 을 설정하세요."
        f" (/api/v1/models HTTP {status})"
    )


def chat_completions(
    model: str,
    messages: list[dict],
    *,
    temperature: float = 0.2,
    max_tokens: int = 512,
    response_format: dict | None = None,
    timeout: float = 600.0,
) -> tuple[int, dict | list | str, str, float]:
    # Documented payload parameters:
    # https://lmstudio.ai/docs/developer/openai-compat/chat-completions
    # response_format is documented separately:
    # https://lmstudio.ai/docs/developer/openai-compat/structured-output
    body: dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if response_format is not None:
        body["response_format"] = response_format
    return http_json("POST", f"{base_url()}/chat/completions", body, timeout=timeout)


def native_chat(
    model: str,
    input_items: str | list[dict],
    *,
    system_prompt: str | None = None,
    temperature: float = 0.2,
    max_output_tokens: int = 512,
    store: bool = False,
    timeout: float = 600.0,
) -> tuple[int, dict | list | str, str, float]:
    # https://lmstudio.ai/docs/developer/rest/chat
    body: dict = {
        "model": model,
        "input": input_items,
        "temperature": temperature,
        "max_output_tokens": max_output_tokens,
        "store": store,
    }
    if system_prompt:
        body["system_prompt"] = system_prompt
    return http_json("POST", f"{server_root()}/api/v1/chat", body, timeout=timeout)


def write_result(name: str, payload: dict) -> Path:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = RESULTS_DIR / f"{name}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def verdict(ok: bool) -> str:
    return "통과" if ok else "실패"


def add_common_args(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser.add_argument(
        "--model",
        default=None,
        help="사용할 모델 id. 생략하면 LM_STUDIO_MODEL 또는 로드된 비전 모델을 씁니다.",
    )
    return parser


def resolve_model(cli_model: str | None) -> tuple[str, dict]:
    if cli_model:
        os.environ["LM_STUDIO_MODEL"] = cli_model
    return pick_model()


def print_header(title: str) -> None:
    print(f"\n=== {title} ===")
    print(f"서버: {base_url()}")


def warn_if_mlx(info: dict | None) -> None:
    if not info:
        return
    fmt = info.get("format")
    if fmt == "mlx":
        eprint(
            "주의: 이 모델 형식은 MLX입니다. LM Studio 문서에 따르면 MLX는 Apple Silicon용입니다. "
            "Windows + AMD GPU에서는 GGUF(llama.cpp)를 써야 합니다. "
            "https://lmstudio.ai/docs/app"
        )
