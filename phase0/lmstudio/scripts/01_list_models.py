#!/usr/bin/env python3
"""Check that the LM Studio server is up and list models.

Endpoints used (official docs):
  GET http://localhost:1234/v1/models
    https://lmstudio.ai/docs/developer/openai-compat/models
  GET http://localhost:1234/api/v1/models
    https://lmstudio.ai/docs/developer/rest/list
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    base_url,
    http_json,
    pick_model,
    print_header,
    server_root,
    verdict,
    warn_if_mlx,
    write_result,
)


def main() -> int:
    print_header("01. 서버 연결 및 모델 목록")
    openai_status, openai_body, openai_raw, openai_elapsed = http_json(
        "GET", f"{base_url()}/models", timeout=30
    )
    native_status, native_body, native_raw, native_elapsed = http_json(
        "GET", f"{server_root()}/api/v1/models", timeout=30
    )

    openai_ok = openai_status == 200 and isinstance(openai_body, dict) and "data" in openai_body
    native_ok = native_status == 200 and isinstance(native_body, dict) and "models" in native_body

    print(f"GET /v1/models        → HTTP {openai_status}  ({openai_elapsed:.2f}s)")
    print(f"GET /api/v1/models    → HTTP {native_status}  ({native_elapsed:.2f}s)")

    if openai_ok:
        rows = openai_body.get("data") or []
        print(f"OpenAI 호환 목록 ({len(rows)}개):")
        for item in rows:
            if isinstance(item, dict):
                print(f"  - {item.get('id')}")
    else:
        print("OpenAI 호환 목록을 읽지 못했습니다.")
        print(openai_raw[:1000])

    catalog = []
    if native_ok:
        catalog = native_body.get("models") or []
        print(f"\nREST 상세 목록 ({len(catalog)}개):")
        for item in catalog:
            if not isinstance(item, dict):
                continue
            caps = item.get("capabilities") if isinstance(item.get("capabilities"), dict) else {}
            loaded = item.get("loaded_instances") if isinstance(item.get("loaded_instances"), list) else []
            q = item.get("quantization") if isinstance(item.get("quantization"), dict) else {}
            cfg = loaded[0].get("config") if loaded and isinstance(loaded[0], dict) else {}
            print(f"  - key: {item.get('key')}")
            print(f"    이름: {item.get('display_name')}  형식: {item.get('format')}  양자화: {q.get('name')}")
            print(f"    비전(이미지) 지원: {caps.get('vision')}  로드됨: {bool(loaded)}")
            print(f"    모델 최대 컨텍스트: {item.get('max_context_length')}")
            if loaded and isinstance(cfg, dict):
                print(f"    현재 로드 컨텍스트: {cfg.get('context_length')}")
                print(f"    Flash Attention: {cfg.get('flash_attention')}")
                print(f"    KV 캐시 GPU 오프로드: {cfg.get('offload_kv_cache_to_gpu')}")
            if item.get("format") == "mlx":
                print("    주의: MLX는 Apple Silicon용입니다. Windows에서는 GGUF를 쓰세요.")

    selected = None
    selected_info = None
    try:
        selected, meta = pick_model()
        selected_info = meta.get("info")
        print(f"\n이 테스트들이 사용할 모델: {selected}  (선택 기준: {meta.get('source')})")
        warn_if_mlx(selected_info if isinstance(selected_info, dict) else None)
        if isinstance(selected_info, dict) and selected_info.get("vision") is False:
            print("주의: 이 모델은 capabilities.vision=false 입니다. 이미지 테스트가 실패할 수 있습니다.")
        if isinstance(selected_info, dict) and not selected_info.get("loaded"):
            print(
                "주의: 모델이 아직 메모리에 없습니다. Just-In-Time 로딩이 켜져 있으면 첫 요청에서 로드될 수 있습니다."
            )
    except RuntimeError as exc:
        print(exc)

    result = {
        "check": "01_list_models",
        "pass": bool(openai_ok),
        "openai_compat": {
            "url": f"{base_url()}/models",
            "http_status": openai_status,
            "elapsed_seconds": round(openai_elapsed, 3),
            "ok": openai_ok,
            "body": openai_body if openai_ok else openai_raw[:2000],
        },
        "rest_v1": {
            "url": f"{server_root()}/api/v1/models",
            "http_status": native_status,
            "elapsed_seconds": round(native_elapsed, 3),
            "ok": native_ok,
            "models_summary": [
                {
                    "key": m.get("key"),
                    "format": m.get("format"),
                    "quantization": (m.get("quantization") or {}).get("name")
                    if isinstance(m.get("quantization"), dict)
                    else None,
                    "vision": (m.get("capabilities") or {}).get("vision")
                    if isinstance(m.get("capabilities"), dict)
                    else None,
                    "max_context_length": m.get("max_context_length"),
                    "loaded": bool(m.get("loaded_instances")),
                    "loaded_context_length": (
                        (m.get("loaded_instances") or [{}])[0].get("config", {}).get("context_length")
                        if m.get("loaded_instances")
                        else None
                    ),
                }
                for m in catalog
                if isinstance(m, dict)
            ],
        },
        "selected_model": selected,
        "notes": "컨텍스트 길이와 로드 설정은 /api/v1/models 의 loaded_instances.config 값을 그대로 기록했습니다.",
    }
    path = write_result("01_list_models", result)
    print(f"\n결과: {verdict(result['pass'])}")
    print(f"저장: {path}")
    if not result["pass"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
