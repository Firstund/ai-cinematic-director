"""One-at-a-time LM Studio client.

Phase 0 (LM Studio 0.4.29, qwen/qwen3-vl Q4_K_M, Vulkan, context 8192) accepted
OpenAI-compatible chat completions with image_url JPEGs and response_format
json_schema. It rejected every MP4 path. This client sends images only.

Requests share one lock so two analyses cannot hit the GPU together. Cancel
is checked before a request starts and while it waits for the lock. A request
already on the wire is closed if the job is cancelled.
"""

from __future__ import annotations

import threading
from typing import Any, Callable

import httpx

from cinematic_director.config import DEFAULT_LM_MODEL
from cinematic_director.errors import JobCancelled, UserFacingError
from cinematic_director.lmstudio import bearer_token, check_connection, server_root

_QUEUE = threading.Lock()
DEFAULT_TIMEOUT_S = 180.0
TEST_TIMEOUT_S = 60.0


class LmRequestError(UserFacingError):
    def __init__(self, message: str):
        super().__init__(message, status_code=502, code="lm_studio")


def check_model(base_url: str, api_key: str | None, model: str, timeout: float = 5.0) -> dict[str, Any]:
    """Connection report plus whether the configured model id is listed and loaded."""
    report = check_connection(base_url, api_key, timeout=timeout)
    model_id = (model or "").strip() or DEFAULT_LM_MODEL
    openai_ids = list((report.get("openai_models") or {}).get("ids") or [])
    native = list((report.get("native_models") or {}).get("models") or [])
    native_match = next((item for item in native if item.get("key") == model_id), None)
    listed = model_id in openai_ids or native_match is not None
    loaded = bool(native_match and native_match.get("loaded"))
    vision = native_match.get("vision") if native_match else None
    context = None
    exposed = False
    if native_match and native_match.get("context_length_exposed"):
        context = native_match.get("loaded_context_length")
        exposed = True
    notes = list(report.get("notes") or [])
    if report.get("reachable") and not listed:
        notes.append(
            f"설정한 모델 id '{model_id}' 가 서버 목록에 없습니다. "
            "LM Studio에 받은 모델 이름을 그대로 넣으세요. Phase 0에서 쓴 id는 qwen/qwen3-vl 입니다."
        )
    elif listed and not loaded:
        notes.append(
            f"'{model_id}' 는 목록에 있지만 아직 로드되지 않았습니다. LM Studio에서 그 모델을 로드한 뒤 다시 시험하세요."
        )
    report.update(
        {
            "configured_model": model_id,
            "model_listed": bool(listed),
            "model_loaded": bool(loaded) if report.get("reachable") else None,
            "model_vision": vision,
            "model_context_length": context,
            "model_context_exposed": exposed,
            "notes": notes,
        }
    )
    return report


class LmClient:
    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        model: str,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        transport_retries: int = 2,
        retry_pause_s: float = 0.4,
        cancel: Callable[[], bool] | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_s = timeout_s
        self.transport_retries = transport_retries
        self.retry_pause_s = retry_pause_s
        self.cancel = cancel

    def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        response_format: dict[str, Any] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1200,
    ) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if response_format is not None:
            body["response_format"] = response_format
        payload = self._post_json("/chat/completions", body)
        content = _content(payload)
        if not content:
            raise LmRequestError("LM Studio 응답에 문장이 없습니다.")
        return content

    def _post_json(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        token = bearer_token(self.api_key)
        headers = {"Authorization": f"Bearer {token}"}
        url = f"{self.base_url}{path}"
        last_error = "LM Studio 요청이 실패했습니다."
        attempts = self.transport_retries + 1
        for attempt in range(attempts):
            self._raise_if_cancelled()
            try:
                payload = self._locked_post(url, headers, body, token)
            except JobCancelled:
                raise
            except LmRequestError as exc:
                last_error = exc.message
                if attempt + 1 >= attempts or not _retryable_message(exc.message):
                    raise
                self._pause()
                continue
            return payload
        raise LmRequestError(last_error)

    def _locked_post(self, url: str, headers: dict[str, str], body: dict[str, Any], token: str) -> dict[str, Any]:
        self._wait_for_turn()
        try:
            self._raise_if_cancelled()
            return _post_cancellable(url, headers, body, self.timeout_s, token, self.cancel)
        finally:
            _QUEUE.release()

    def _wait_for_turn(self) -> None:
        while True:
            self._raise_if_cancelled()
            if _QUEUE.acquire(timeout=0.2):
                return

    def _raise_if_cancelled(self) -> None:
        if self.cancel and self.cancel():
            raise JobCancelled()

    def _pause(self) -> None:
        if self.retry_pause_s <= 0:
            return
        import time

        deadline = time.monotonic() + self.retry_pause_s
        while time.monotonic() < deadline:
            self._raise_if_cancelled()
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))


def ping_model(base_url: str, api_key: str | None, model: str, timeout_s: float = TEST_TIMEOUT_S) -> dict[str, Any]:
    """Ask the loaded model for one short reply. This does not judge scene quality."""
    report = check_model(base_url, api_key, model, timeout=min(8.0, timeout_s))
    if not report.get("reachable"):
        return {"ok": False, "detail": "LM Studio 서버에 연결하지 못했습니다.", "report": report, "reply": None}
    if report.get("auth_ok") is False:
        return {"ok": False, "detail": "서버가 인증을 거절했습니다.", "report": report, "reply": None}
    if not report.get("model_listed"):
        return {
            "ok": False,
            "detail": f"모델 '{report['configured_model']}' 가 목록에 없습니다.",
            "report": report,
            "reply": None,
        }
    if not report.get("model_loaded"):
        return {
            "ok": False,
            "detail": f"모델 '{report['configured_model']}' 가 로드되어 있지 않습니다.",
            "report": report,
            "reply": None,
        }
    client = LmClient(report["base_url"], api_key, report["configured_model"], timeout_s=timeout_s, transport_retries=0)
    try:
        reply = client.complete(
            [{"role": "user", "content": "한 단어로만 답하세요: 확인"}],
            temperature=0,
            max_tokens=16,
        )
    except JobCancelled:
        raise
    except UserFacingError as exc:
        return {"ok": False, "detail": exc.message, "report": report, "reply": None}
    excerpt = reply.strip().replace("\n", " ")[:80]
    return {
        "ok": True,
        "detail": f"모델이 응답했습니다. 받은 앞부분: {excerpt}",
        "report": report,
        "reply": excerpt,
    }


def _post_cancellable(
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
    timeout_s: float,
    token: str,
    cancel: Callable[[], bool] | None,
) -> dict[str, Any]:
    timeout = httpx.Timeout(timeout_s, connect=min(10.0, timeout_s))
    holder: dict[str, Any] = {}
    client = httpx.Client(timeout=timeout)

    def run() -> None:
        try:
            response = client.post(url, headers=headers, json=body)
            holder["response"] = response
        except Exception as exc:  # noqa: BLE001 — surfaced as a Korean sentence
            holder["error"] = exc

    worker = threading.Thread(target=run, name="lm-studio-request", daemon=True)
    worker.start()
    while worker.is_alive():
        worker.join(0.25)
        if cancel and cancel():
            client.close()
            worker.join(2)
            raise JobCancelled()
    client.close()
    if "error" in holder:
        exc = holder["error"]
        text = _redact(str(exc), token)
        if isinstance(exc, httpx.TimeoutException):
            raise LmRequestError(f"LM Studio가 {timeout_s:.0f}초 안에 응답하지 않았습니다.")
        raise LmRequestError(f"LM Studio에 연결하지 못했습니다. {text}")
    response = holder.get("response")
    if response is None:
        raise LmRequestError("LM Studio 응답을 받지 못했습니다.")
    return _interpret(response, token)


def _interpret(response: httpx.Response, token: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        text = _redact(response.text[:300], token)
        raise LmRequestError(f"LM Studio가 JSON이 아닌 응답을 보냈습니다. {text}") from exc
    if response.status_code >= 400:
        message = _error_message(payload) or f"HTTP {response.status_code}"
        raise LmRequestError(f"LM Studio 오류 (HTTP {response.status_code}): {_redact(message, token)}")
    if not isinstance(payload, dict):
        raise LmRequestError("LM Studio 응답의 모양이 객체가 아닙니다.")
    return payload


def _content(payload: dict[str, Any]) -> str | None:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    if isinstance(content, str):
        return content
    return None


def _error_message(payload: Any) -> str | None:
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return error["message"]
        if isinstance(error, str):
            return error
        if isinstance(payload.get("message"), str):
            return payload["message"]
    return None


def _retryable_message(message: str) -> bool:
    if "HTTP 400" in message or "HTTP 401" in message or "HTTP 403" in message or "HTTP 404" in message:
        return False
    return True


def _redact(text: str, token: str) -> str:
    if token and token != "lm-studio" and token in text:
        return text.replace(token, "••••")
    return text


def context_budget(report: dict[str, Any]) -> int:
    """Use the loaded context when the server reports it. Otherwise Phase 0's 8192."""
    if report.get("model_context_exposed") and isinstance(report.get("model_context_length"), int):
        return int(report["model_context_length"])
    if report.get("context_length_exposed") and isinstance(report.get("loaded_context_length"), int):
        return int(report["loaded_context_length"])
    return 8192


def frames_for_budget(context_tokens: int, text_chars: int) -> int:
    """Phase 0: 8 frames were about 970 input tokens. Keep a reserve for the reply."""
    text_tokens = max(1, text_chars // 3)
    room = context_tokens - 900 - 1400 - text_tokens
    per_frame = 130
    if room < per_frame:
        return 1
    return max(1, min(8, room // per_frame))


def native_root(base_url: str) -> str:
    return server_root(base_url)
