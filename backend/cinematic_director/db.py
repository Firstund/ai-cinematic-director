"""SQLite storage for projects, replays, jobs, checkpoints, and logs."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def new_id() -> str:
    return uuid.uuid4().hex


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    workspace_dir TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS replays (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    job_id TEXT,
    original_path TEXT NOT NULL,
    entered_path TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    copy_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    imported_at TEXT NOT NULL,
    report_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    result_json TEXT,
    error TEXT,
    current_step TEXT,
    progress_current INTEGER NOT NULL DEFAULT 0,
    progress_total INTEGER NOT NULL DEFAULT 0,
    steps_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    step_index INTEGER NOT NULL,
    step_name TEXT NOT NULL,
    state_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (job_id, step_index)
);

CREATE TABLE IF NOT EXISTS job_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    level TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_project ON jobs(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_logs_job ON job_logs(job_id, id);
CREATE INDEX IF NOT EXISTS idx_replays_project ON replays(project_id, imported_at);

CREATE TABLE IF NOT EXISTS extractions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    replay_id TEXT NOT NULL,
    job_id TEXT,
    sha256 TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    output_dir TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS timeline_sections (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    replay_id TEXT NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    label TEXT NOT NULL,
    lead_player_uuid TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_extractions_replay ON extractions(project_id, replay_id, created_at);
CREATE INDEX IF NOT EXISTS idx_sections_replay ON timeline_sections(project_id, replay_id, start_ms);

CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    replay_id TEXT,
    job_id TEXT,
    original_path TEXT NOT NULL,
    entered_path TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    copy_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    imported_at TEXT NOT NULL,
    probe_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS time_mappings (
    video_id TEXT PRIMARY KEY,
    id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    replay_id TEXT,
    offset_ms REAL NOT NULL,
    speed REAL NOT NULL,
    method TEXT NOT NULL,
    points_json TEXT NOT NULL,
    document_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS frame_sets (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    video_id TEXT NOT NULL,
    job_id TEXT,
    manifest_path TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analysis_replays (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    replay_id TEXT NOT NULL,
    job_id TEXT,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    source_sha256 TEXT NOT NULL,
    options_json TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_videos_project ON videos(project_id, imported_at);
CREATE INDEX IF NOT EXISTS idx_analysis_project ON analysis_replays(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_frames_video ON frame_sets(project_id, video_id, created_at);
"""


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _init(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(SCHEMA)
                columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
                if "progress_detail" not in columns:
                    conn.execute("ALTER TABLE jobs ADD COLUMN progress_detail TEXT")
            finally:
                conn.close()

    def _read(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            conn = self._connect()
            try:
                return list(conn.execute(sql, params))
            finally:
                conn.close()

    def _write(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                cur = conn.execute(sql, params)
                conn.execute("COMMIT")
                return cur.rowcount
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def setting_get(self, key: str) -> str | None:
        rows = self._read("SELECT value FROM settings WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def setting_set(self, key: str, value: str) -> None:
        self._write(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def project_insert(self, project_id: str, name: str, workspace: str) -> dict[str, Any]:
        now = utcnow()
        self._write(
            "INSERT INTO projects(id, name, created_at, updated_at, workspace_dir) VALUES(?, ?, ?, ?, ?)",
            (project_id, name, now, now, workspace),
        )
        project = self.project_get(project_id)
        assert project is not None
        return project

    def project_list(self) -> list[dict[str, Any]]:
        rows = self._read("SELECT * FROM projects ORDER BY created_at DESC")
        return [dict(row) for row in rows]

    def project_get(self, project_id: str) -> dict[str, Any] | None:
        rows = self._read("SELECT * FROM projects WHERE id = ?", (project_id,))
        return dict(rows[0]) if rows else None

    def project_rename(self, project_id: str, name: str) -> bool:
        return (
            self._write(
                "UPDATE projects SET name = ?, updated_at = ? WHERE id = ?",
                (name, utcnow(), project_id),
            )
            == 1
        )

    def project_delete(self, project_id: str) -> bool:
        return self._write("DELETE FROM projects WHERE id = ?", (project_id,)) == 1

    def replay_upsert(self, record: dict[str, Any]) -> None:
        report = record["report"]
        self._write(
            """
            INSERT INTO replays(
                id, project_id, job_id, original_path, entered_path, original_filename,
                copy_path, sha256, size_bytes, imported_at, report_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                job_id = excluded.job_id,
                original_path = excluded.original_path,
                entered_path = excluded.entered_path,
                original_filename = excluded.original_filename,
                copy_path = excluded.copy_path,
                sha256 = excluded.sha256,
                size_bytes = excluded.size_bytes,
                imported_at = excluded.imported_at,
                report_json = excluded.report_json
            """,
            (
                record["id"],
                record["project_id"],
                record.get("job_id"),
                record["original_path"],
                record["entered_path"],
                record["original_filename"],
                record["copy_path"],
                record["sha256"],
                record["size_bytes"],
                record["imported_at"],
                json.dumps(report, ensure_ascii=False),
            ),
        )

    def replay_list(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._read(
            "SELECT * FROM replays WHERE project_id = ? ORDER BY imported_at DESC",
            (project_id,),
        )
        return [_replay(row) for row in rows]

    def replay_get(self, replay_id: str) -> dict[str, Any] | None:
        rows = self._read("SELECT * FROM replays WHERE id = ?", (replay_id,))
        return _replay(rows[0]) if rows else None

    def job_insert(
        self,
        job_id: str,
        project_id: str,
        job_type: str,
        payload: dict[str, Any],
        steps: list[dict[str, str]],
    ) -> dict[str, Any]:
        now = utcnow()
        self._write(
            """
            INSERT INTO jobs(
                id, project_id, type, status, payload_json, result_json, error,
                current_step, progress_current, progress_total, steps_json,
                created_at, updated_at, started_at, finished_at
            ) VALUES(?, ?, ?, 'queued', ?, NULL, NULL, NULL, 0, ?, ?, ?, ?, NULL, NULL)
            """,
            (
                job_id,
                project_id,
                job_type,
                json.dumps(payload, ensure_ascii=False),
                len(steps),
                json.dumps(steps, ensure_ascii=False),
                now,
                now,
            ),
        )
        job = self.job_get(job_id)
        assert job is not None
        return job

    def job_get(self, job_id: str) -> dict[str, Any] | None:
        rows = self._read("SELECT * FROM jobs WHERE id = ?", (job_id,))
        return _job(rows[0]) if rows else None

    def job_list(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._read(
            "SELECT * FROM jobs WHERE project_id = ? ORDER BY created_at DESC",
            (project_id,),
        )
        return [_job(row) for row in rows]

    def jobs_by_status(self, status: str) -> list[dict[str, Any]]:
        rows = self._read("SELECT * FROM jobs WHERE status = ? ORDER BY created_at", (status,))
        return [_job(row) for row in rows]

    def job_claim(self, job_id: str) -> bool:
        now = utcnow()
        return (
            self._write(
                """
                UPDATE jobs
                SET status = 'running',
                    started_at = COALESCE(started_at, ?),
                    finished_at = NULL,
                    error = NULL,
                    updated_at = ?
                WHERE id = ? AND status = 'queued'
                """,
                (now, now, job_id),
            )
            == 1
        )

    def job_set_progress(
        self,
        job_id: str,
        current_step: str,
        progress_current: int,
        progress_total: int,
        detail: str | None = None,
    ) -> None:
        if detail is None:
            self._write(
                """
                UPDATE jobs
                SET current_step = ?, progress_current = ?, progress_total = ?, updated_at = ?
                WHERE id = ?
                """,
                (current_step, progress_current, progress_total, utcnow(), job_id),
            )
            return
        self._write(
            """
            UPDATE jobs
            SET current_step = ?, progress_current = ?, progress_total = ?, progress_detail = ?, updated_at = ?
            WHERE id = ?
            """,
            (current_step, progress_current, progress_total, detail, utcnow(), job_id),
        )

    def job_finish(self, job_id: str, status: str, *, error: str | None, result: dict[str, Any] | None) -> None:
        now = utcnow()
        self._write(
            """
            UPDATE jobs
            SET status = ?, error = ?, result_json = ?, finished_at = ?, updated_at = ?,
                progress_current = CASE WHEN ? = 'succeeded' THEN progress_total ELSE progress_current END
            WHERE id = ?
            """,
            (
                status,
                error,
                json.dumps(result, ensure_ascii=False) if result is not None else None,
                now,
                now,
                status,
                job_id,
            ),
        )

    def job_request_cancel(self, job_id: str) -> str | None:
        """Return the new status, or None if this job cannot be cancelled.

        Queued jobs become cancelled immediately. Running jobs become
        cancel_requested so the worker can stop between steps. A job that
        flips from queued to running between the read and the update is
        tried once more.
        """
        for _ in range(2):
            rows = self._read("SELECT status FROM jobs WHERE id = ?", (job_id,))
            if not rows:
                return None
            status = rows[0]["status"]
            now = utcnow()
            if status == "queued":
                changed = self._write(
                    """
                    UPDATE jobs
                    SET status = 'cancelled', finished_at = ?, updated_at = ?, error = NULL
                    WHERE id = ? AND status = 'queued'
                    """,
                    (now, now, job_id),
                )
                if changed == 1:
                    return "cancelled"
                continue
            if status == "cancel_requested":
                return status
            if status == "running":
                self._write(
                    """
                    UPDATE jobs SET status = 'cancel_requested', updated_at = ?
                    WHERE id = ? AND status = 'running'
                    """,
                    (now, job_id),
                )
                current = self.job_get(job_id)
                return current["status"] if current else None
            return None
        current = self.job_get(job_id)
        return current["status"] if current else None

    def job_requeue(self, job_id: str, *, clear_checkpoints: bool) -> bool:
        now = utcnow()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                allowed = ("failed", "interrupted", "cancelled", "succeeded") if clear_checkpoints else (
                    "failed",
                    "interrupted",
                    "cancelled",
                )
                placeholders = ",".join("?" for _ in allowed)
                cur = conn.execute(
                    f"""
                    UPDATE jobs
                    SET status = 'queued', error = NULL, result_json = NULL,
                        finished_at = NULL, current_step = NULL,
                        progress_current = 0, updated_at = ?
                    WHERE id = ? AND status IN ({placeholders})
                    """,
                    (now, job_id, *allowed),
                )
                if cur.rowcount != 1:
                    conn.execute("ROLLBACK")
                    return False
                if clear_checkpoints:
                    conn.execute("DELETE FROM checkpoints WHERE job_id = ?", (job_id,))
                conn.execute("COMMIT")
                return True
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def checkpoint_add(self, job_id: str, step_index: int, step_name: str, state: dict[str, Any]) -> None:
        self._write(
            """
            INSERT INTO checkpoints(job_id, step_index, step_name, state_json, created_at)
            VALUES(?, ?, ?, ?, ?)
            """,
            (job_id, step_index, step_name, json.dumps(state, ensure_ascii=False), utcnow()),
        )

    def checkpoints(self, job_id: str) -> list[dict[str, Any]]:
        rows = self._read(
            "SELECT step_index, step_name, state_json, created_at FROM checkpoints WHERE job_id = ? ORDER BY step_index",
            (job_id,),
        )
        out = []
        for row in rows:
            out.append(
                {
                    "step_index": row["step_index"],
                    "step_name": row["step_name"],
                    "state": json.loads(row["state_json"]),
                    "created_at": row["created_at"],
                }
            )
        return out

    def extraction_insert(
        self,
        extraction_id: str,
        project_id: str,
        replay_id: str,
        job_id: str | None,
        sha256: str,
        extractor_version: str,
        output_dir: str,
        summary: dict[str, Any],
    ) -> None:
        self._write(
            """
            INSERT INTO extractions(
                id, project_id, replay_id, job_id, sha256, extractor_version, output_dir, summary_json, created_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                extraction_id,
                project_id,
                replay_id,
                job_id,
                sha256,
                extractor_version,
                output_dir,
                json.dumps(summary, ensure_ascii=False),
                utcnow(),
            ),
        )

    def extraction_latest(self, project_id: str, replay_id: str) -> dict[str, Any] | None:
        rows = self._read(
            """
            SELECT * FROM extractions
            WHERE project_id = ? AND replay_id = ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (project_id, replay_id),
        )
        if not rows:
            return None
        row = rows[0]
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "replay_id": row["replay_id"],
            "job_id": row["job_id"],
            "sha256": row["sha256"],
            "extractor_version": row["extractor_version"],
            "output_dir": row["output_dir"],
            "summary": json.loads(row["summary_json"]),
            "created_at": row["created_at"],
        }

    def section_insert(
        self,
        section_id: str,
        project_id: str,
        replay_id: str,
        start_ms: int,
        end_ms: int,
        label: str,
        lead_player_uuid: str | None,
    ) -> None:
        now = utcnow()
        self._write(
            """
            INSERT INTO timeline_sections(
                id, project_id, replay_id, start_ms, end_ms, label, lead_player_uuid, created_at, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (section_id, project_id, replay_id, start_ms, end_ms, label, lead_player_uuid, now, now),
        )

    def section_list(self, project_id: str, replay_id: str) -> list[dict[str, Any]]:
        rows = self._read(
            """
            SELECT * FROM timeline_sections
            WHERE project_id = ? AND replay_id = ?
            ORDER BY start_ms, created_at
            """,
            (project_id, replay_id),
        )
        return [_section(row) for row in rows]

    def section_get(self, section_id: str) -> dict[str, Any] | None:
        rows = self._read("SELECT * FROM timeline_sections WHERE id = ?", (section_id,))
        return _section(rows[0]) if rows else None

    def section_update(
        self,
        section_id: str,
        start_ms: int,
        end_ms: int,
        label: str,
        lead_player_uuid: str | None,
    ) -> None:
        self._write(
            """
            UPDATE timeline_sections
            SET start_ms = ?, end_ms = ?, label = ?, lead_player_uuid = ?, updated_at = ?
            WHERE id = ?
            """,
            (start_ms, end_ms, label, lead_player_uuid, utcnow(), section_id),
        )

    def section_delete(self, section_id: str) -> bool:
        return self._write("DELETE FROM timeline_sections WHERE id = ?", (section_id,)) == 1

    def log_add(self, job_id: str, level: str, message: str) -> dict[str, Any]:
        now = utcnow()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                cur = conn.execute(
                    "INSERT INTO job_logs(job_id, level, message, created_at) VALUES(?, ?, ?, ?)",
                    (job_id, level, message, now),
                )
                conn.execute("COMMIT")
                log_id = cur.lastrowid
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()
        return {"id": log_id, "level": level, "message": message, "created_at": now}

    def video_upsert(self, record: dict[str, Any]) -> None:
        self._write(
            """
            INSERT INTO videos(
                id, project_id, replay_id, job_id, original_path, entered_path, original_filename,
                copy_path, sha256, size_bytes, imported_at, probe_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                replay_id = excluded.replay_id,
                job_id = excluded.job_id,
                original_path = excluded.original_path,
                entered_path = excluded.entered_path,
                original_filename = excluded.original_filename,
                copy_path = excluded.copy_path,
                sha256 = excluded.sha256,
                size_bytes = excluded.size_bytes,
                imported_at = excluded.imported_at,
                probe_json = excluded.probe_json
            """,
            (
                record["id"],
                record["project_id"],
                record.get("replay_id"),
                record.get("job_id"),
                record["original_path"],
                record["entered_path"],
                record["original_filename"],
                record["copy_path"],
                record["sha256"],
                record["size_bytes"],
                utcnow(),
                json.dumps(record["probe"], ensure_ascii=False),
            ),
        )

    def video_list(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._read(
            "SELECT * FROM videos WHERE project_id = ? ORDER BY imported_at DESC",
            (project_id,),
        )
        return [_video(row) for row in rows]

    def video_get(self, video_id: str) -> dict[str, Any] | None:
        rows = self._read("SELECT * FROM videos WHERE id = ?", (video_id,))
        return _video(rows[0]) if rows else None

    def mapping_upsert(self, video_id: str, project_id: str, document: dict[str, Any]) -> None:
        self._write(
            """
            INSERT INTO time_mappings(
                video_id, id, project_id, replay_id, offset_ms, speed, method, points_json, document_json, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(video_id) DO UPDATE SET
                replay_id = excluded.replay_id,
                offset_ms = excluded.offset_ms,
                speed = excluded.speed,
                method = excluded.method,
                points_json = excluded.points_json,
                document_json = excluded.document_json,
                updated_at = excluded.updated_at
            """,
            (
                video_id,
                document.get("id") or new_id(),
                project_id,
                document.get("replayId"),
                float(document.get("offsetMs") or 0),
                float(document.get("speed") or 1),
                str(document.get("method") or "default"),
                json.dumps(document.get("points") or [], ensure_ascii=False),
                json.dumps(document, ensure_ascii=False),
                utcnow(),
            ),
        )

    def mapping_get(self, video_id: str) -> dict[str, Any] | None:
        rows = self._read("SELECT document_json FROM time_mappings WHERE video_id = ?", (video_id,))
        if not rows:
            return None
        return json.loads(rows[0]["document_json"])

    def frame_set_insert(
        self,
        frame_set_id: str,
        project_id: str,
        video_id: str,
        job_id: str | None,
        manifest_path: str,
    ) -> None:
        self._write(
            """
            INSERT INTO frame_sets(id, project_id, video_id, job_id, manifest_path, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (frame_set_id, project_id, video_id, job_id, manifest_path, utcnow()),
        )

    def analysis_insert(
        self,
        export_id: str,
        project_id: str,
        replay_id: str,
        job_id: str | None,
        path: str,
        sha256: str,
        size_bytes: int,
        source_sha256: str,
        options: dict[str, Any],
        summary: dict[str, Any],
    ) -> None:
        self._write(
            """
            INSERT INTO analysis_replays(
                id, project_id, replay_id, job_id, path, sha256, size_bytes,
                source_sha256, options_json, summary_json, created_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                export_id,
                project_id,
                replay_id,
                job_id,
                path,
                sha256,
                size_bytes,
                source_sha256,
                json.dumps(options, ensure_ascii=False),
                json.dumps(summary, ensure_ascii=False),
                utcnow(),
            ),
        )

    def analysis_list(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._read(
            "SELECT * FROM analysis_replays WHERE project_id = ? ORDER BY created_at DESC",
            (project_id,),
        )
        return [_analysis(row) for row in rows]

    def analysis_get(self, export_id: str) -> dict[str, Any] | None:
        rows = self._read("SELECT * FROM analysis_replays WHERE id = ?", (export_id,))
        return _analysis(rows[0]) if rows else None

    def frame_set_latest(self, project_id: str, video_id: str) -> dict[str, Any] | None:
        rows = self._read(
            """
            SELECT * FROM frame_sets
            WHERE project_id = ? AND video_id = ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (project_id, video_id),
        )
        if not rows:
            return None
        row = rows[0]
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "video_id": row["video_id"],
            "job_id": row["job_id"],
            "manifest_path": row["manifest_path"],
            "created_at": row["created_at"],
        }

    def logs(self, job_id: str, limit: int = 200) -> list[dict[str, Any]]:
        rows = self._read(
            """
            SELECT id, level, message, created_at FROM (
                SELECT id, level, message, created_at
                FROM job_logs WHERE job_id = ?
                ORDER BY id DESC LIMIT ?
            ) ORDER BY id
            """,
            (job_id, limit),
        )
        return [dict(row) for row in rows]


def _job(row: sqlite3.Row) -> dict[str, Any]:
    result = json.loads(row["result_json"]) if row["result_json"] else None
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "type": row["type"],
        "status": row["status"],
        "payload": json.loads(row["payload_json"]),
        "result": result,
        "error": row["error"],
        "current_step": row["current_step"],
        "progress_current": row["progress_current"],
        "progress_total": row["progress_total"],
        "steps": json.loads(row["steps_json"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "progress_detail": row["progress_detail"] if "progress_detail" in row.keys() else None,
    }


def _section(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "replay_id": row["replay_id"],
        "start_ms": row["start_ms"],
        "end_ms": row["end_ms"],
        "label": row["label"],
        "lead_player_uuid": row["lead_player_uuid"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _analysis(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "replay_id": row["replay_id"],
        "job_id": row["job_id"],
        "path": row["path"],
        "sha256": row["sha256"],
        "size_bytes": row["size_bytes"],
        "source_sha256": row["source_sha256"],
        "options": json.loads(row["options_json"]),
        "summary": json.loads(row["summary_json"]),
        "created_at": row["created_at"],
    }


def _video(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "replay_id": row["replay_id"],
        "job_id": row["job_id"],
        "original_path": row["original_path"],
        "entered_path": row["entered_path"],
        "original_filename": row["original_filename"],
        "copy_path": row["copy_path"],
        "sha256": row["sha256"],
        "size_bytes": row["size_bytes"],
        "imported_at": row["imported_at"],
        "probe": json.loads(row["probe_json"]),
    }


def _replay(row: sqlite3.Row) -> dict[str, Any]:
    report = json.loads(row["report_json"])
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "job_id": row["job_id"],
        "original_path": row["original_path"],
        "entered_path": row["entered_path"],
        "original_filename": row["original_filename"],
        "copy_path": row["copy_path"],
        "sha256": row["sha256"],
        "size_bytes": row["size_bytes"],
        "imported_at": row["imported_at"],
        **report,
    }
