"""A short job that only exercises checkpoints, logs, and cancel.

It does not read a replay and does not call LM Studio.
"""

from __future__ import annotations

import time
from pathlib import Path

from cinematic_director.errors import JobCancelled, UserFacingError


class _Step:
    def __init__(self, name: str, label: str):
        self.name = name
        self.label = label

    def run(self, ctx) -> dict:
        delay_ms = ctx.payload.get("step_delay_ms", 400)
        try:
            delay_ms = int(delay_ms)
        except (TypeError, ValueError):
            delay_ms = 400
        delay_ms = max(0, min(delay_ms, 10_000))
        ctx.log("info", f"{self.label} 단계입니다.")
        _wait(ctx, delay_ms)
        trace = ctx.payload.get("trace_file")
        if isinstance(trace, str) and trace:
            with open(trace, "a", encoding="utf-8") as handle:
                handle.write(self.name + "\n")
        fail_step = ctx.payload.get("fail_step")
        allow = ctx.payload.get("allow_file")
        if fail_step == self.name:
            allowed = isinstance(allow, str) and bool(allow) and Path(allow).exists()
            if not allowed:
                raise UserFacingError("이 단계에서 일부러 실패했습니다. 이어서 실행하면 여기부터 다시 합니다.")
        return {"step": self.name}


class DemoJob:
    job_type = "demo"
    label = "데모 작업"
    summary = "체크포인트와 로그가 동작하는지 보는 짧은 예시입니다. 리플레이 파일은 건드리지 않습니다."

    def steps(self, payload: dict) -> list:
        del payload
        return [
            _Step("prepare", "준비"),
            _Step("mark", "중간 저장"),
            _Step("finish", "마무리"),
        ]


def _wait(ctx, delay_ms: int) -> None:
    deadline = time.monotonic() + (delay_ms / 1000)
    while time.monotonic() < deadline:
        if ctx.cancelled():
            raise JobCancelled()
        time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
