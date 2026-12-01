"""Run jobs on a background thread and publish progress for SSE clients."""

from __future__ import annotations

import logging
import queue
import threading
from pathlib import Path
from typing import Any, Callable

from cinematic_director.db import Database
from cinematic_director.errors import JobCancelled, UserFacingError
from cinematic_director.jobs.registry import get_job

logger = logging.getLogger(__name__)

TERMINAL = frozenset({"succeeded", "failed", "cancelled", "interrupted"})

INTERRUPTED_MESSAGE = (
    "프로그램을 다시 시작하는 동안 작업이 멈췄습니다. "
    "'이어서 실행'을 누르면 끝난 단계 다음부터 계속합니다."
)
CANCELLED_ON_RESTART = "취소하는 중에 프로그램이 종료되어 작업을 취소했습니다."


class EventHub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: dict[str, list[queue.Queue]] = {}

    def subscribe(self, job_id: str) -> queue.Queue:
        box: queue.Queue = queue.Queue()
        with self._lock:
            self._subs.setdefault(job_id, []).append(box)
        return box

    def unsubscribe(self, job_id: str, box: queue.Queue) -> None:
        with self._lock:
            listeners = self._subs.get(job_id, [])
            if box in listeners:
                listeners.remove(box)
            if not listeners and job_id in self._subs:
                del self._subs[job_id]

    def publish(self, job_id: str, event_type: str, data: dict[str, Any]) -> None:
        with self._lock:
            listeners = list(self._subs.get(job_id, []))
        for box in listeners:
            box.put((event_type, data))


class JobContext:
    def __init__(
        self,
        db: Database,
        job: dict[str, Any],
        workspace: Path,
        publish_log: Callable[[dict[str, Any]], None],
        publish_status: Callable[[], None],
    ):
        self.db = db
        self.job_id = job["id"]
        self.project_id = job["project_id"]
        self.payload = job["payload"]
        self.workspace = workspace
        self.step_name = ""
        self._publish_log = publish_log
        self._publish_status = publish_status

    def log(self, level: str, message: str) -> dict[str, Any]:
        if level not in {"info", "warning", "error"}:
            level = "info"
        row = self.db.log_add(self.job_id, level, message)
        self._publish_log(row)
        return row

    def cancelled(self) -> bool:
        job = self.db.job_get(self.job_id)
        return bool(job and job["status"] in {"cancel_requested", "cancelled"})

    def detail(self, message: str) -> None:
        job = self.db.job_get(self.job_id)
        if job is None:
            return
        self.db.job_set_progress(
            self.job_id,
            self.step_name or job["current_step"] or "",
            job["progress_current"],
            job["progress_total"],
            detail=message,
        )
        self._publish_status()

    def report(self, current: int, total: int, detail: str) -> None:
        """Progress inside a long step, such as one frame at a time."""
        self.db.job_set_progress(self.job_id, self.step_name, current, total, detail=detail)
        self._publish_status()


class JobRunner:
    def __init__(self, db: Database, hub: EventHub):
        self.db = db
        self.hub = hub
        self._lock = threading.Lock()
        self._threads: dict[str, threading.Thread] = {}

    def recover_on_startup(self) -> None:
        for job in self.db.jobs_by_status("running"):
            self.db.job_finish(job["id"], "interrupted", error=INTERRUPTED_MESSAGE, result=None)
            row = self.db.log_add(job["id"], "warning", INTERRUPTED_MESSAGE)
            self.hub.publish(job["id"], "log", row)
            self._publish_status(job["id"])
        for job in self.db.jobs_by_status("cancel_requested"):
            self.db.job_finish(job["id"], "cancelled", error=CANCELLED_ON_RESTART, result=None)
            row = self.db.log_add(job["id"], "warning", CANCELLED_ON_RESTART)
            self.hub.publish(job["id"], "log", row)
            self._publish_status(job["id"])
        for job in self.db.jobs_by_status("queued"):
            self.start(job["id"])

    def start(self, job_id: str) -> None:
        job = self.db.job_get(job_id)
        if job is None or job["status"] != "queued":
            return
        thread = threading.Thread(target=self.run_job, args=(job_id,), name=f"job-{job_id[:8]}", daemon=True)
        with self._lock:
            self._threads[job_id] = thread
            thread.start()

    def shutdown(self) -> None:
        with self._lock:
            threads = list(self._threads.values())
        for thread in threads:
            thread.join(timeout=2)

    def run_job(self, job_id: str) -> None:
        if not self.db.job_claim(job_id):
            return
        job = self.db.job_get(job_id)
        if job is None:
            return
        self._publish_status(job_id)
        try:
            definition = get_job(job["type"])
            project = self.db.project_get(job["project_id"])
            if project is None:
                raise UserFacingError("프로젝트가 없습니다.")
            def publish_log(row: dict[str, Any]) -> None:
                self.hub.publish(job_id, "log", row)

            ctx = JobContext(self.db, job, Path(project["workspace_dir"]), publish_log, lambda: self._publish_status(job_id))
            steps = definition.steps(job["payload"])
            done = {item["step_index"]: item for item in self.db.checkpoints(job_id)}
            last_state: dict[str, Any] = {}
            total = len(steps)
            for index, step in enumerate(steps):
                if ctx.cancelled():
                    self._log(job_id, "info", "작업을 취소했습니다. 끝난 단계는 저장되어 있습니다.")
                    self._finish(job_id, "cancelled", error=None, result=None)
                    return
                if index in done:
                    self._log(job_id, "info", f"이미 끝난 단계라 건너뜁니다: {step.label}")
                    last_state = done[index]["state"]
                    continue
                ctx.step_name = step.name
                self.db.job_set_progress(job_id, step.name, index, total, detail=step.label)
                self._log(job_id, "info", f"단계 시작: {step.label}")
                self._publish_status(job_id)
                try:
                    state = step.run(ctx)
                except JobCancelled:
                    self._log(job_id, "info", "작업을 취소했습니다.")
                    self._finish(job_id, "cancelled", error=None, result=None)
                    return
                except UserFacingError as exc:
                    self._log(job_id, "error", exc.message)
                    self._finish(job_id, "failed", error=exc.message, result=None)
                    return
                except Exception as exc:
                    logger.exception("job %s failed in %s", job_id, step.name)
                    message = f"예기치 않은 오류 ({type(exc).__name__}): {exc}"
                    self._log(job_id, "error", message)
                    self._finish(job_id, "failed", error=message, result=None)
                    return
                if not isinstance(state, dict):
                    state = {"value": state}
                self.db.checkpoint_add(job_id, index, step.name, state)
                self.hub.publish(
                    job_id,
                    "checkpoint",
                    {"step_index": index, "step_name": step.name, "created_at": _checkpoint_time(self.db, job_id, index)},
                )
                last_state = state
                done[index] = {"state": state}
            self._log(job_id, "info", "작업을 마쳤습니다.")
            self._finish(job_id, "succeeded", error=None, result=last_state)
        except UserFacingError as exc:
            self._log(job_id, "error", exc.message)
            self._finish(job_id, "failed", error=exc.message, result=None)
        except Exception as exc:
            logger.exception("job %s failed", job_id)
            message = f"예기치 않은 오류 ({type(exc).__name__}): {exc}"
            self._log(job_id, "error", message)
            self._finish(job_id, "failed", error=message, result=None)

    def _finish(self, job_id: str, status: str, *, error: str | None, result: dict | None) -> None:
        self.db.job_finish(job_id, status, error=error, result=result)
        self._publish_status(job_id)
        job = self.db.job_get(job_id)
        self.hub.publish(job_id, "done", {"status": status, "error": error, "result": job["result"] if job else result})

    def _publish_status(self, job_id: str) -> None:
        job = self.db.job_get(job_id)
        if job is None:
            return
        self.hub.publish(
            job_id,
            "status",
            {
                "status": job["status"],
                "current_step": job["current_step"],
                "progress_current": job["progress_current"],
                "progress_total": job["progress_total"],
                "error": job["error"],
                "result": job["result"],
                "started_at": job["started_at"],
                "finished_at": job["finished_at"],
                "updated_at": job["updated_at"],
                "progress_detail": job.get("progress_detail"),
            },
        )

    def _log(self, job_id: str, level: str, message: str) -> None:
        row = self.db.log_add(job_id, level, message)
        self.hub.publish(job_id, "log", row)


def _checkpoint_time(db: Database, job_id: str, index: int) -> str | None:
    for item in db.checkpoints(job_id):
        if item["step_index"] == index:
            return item["created_at"]
    return None
