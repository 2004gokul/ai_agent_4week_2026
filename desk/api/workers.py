"""Restart-safe SQLite-backed background worker queue for long-running audits."""

from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Any

from desk.agents.orchestrator import LeadOrchestrator
from desk.config import DeskConfig
from desk.db import open_sqlite


class DurableJobQueue:
    """Persists async background audit jobs in SQLite so they survive worker restarts."""

    def __init__(self, db_path: Path, config: DeskConfig | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.config = config or DeskConfig.from_env()
        self._lock = threading.Lock()
        self._init_db()

    def _init_db(self) -> None:
        with open_sqlite(self.db_path, check_same_thread=False) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS background_jobs (
                    job_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    job_type TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL,
                    progress_batches INTEGER DEFAULT 0,
                    total_batches INTEGER DEFAULT 0,
                    result TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def enqueue(self, tenant_id: str, job_type: str, payload: dict[str, Any] | None = None) -> str:
        job_id = f"job-{uuid.uuid4().hex[:10]}"
        with self._lock, open_sqlite(self.db_path, check_same_thread=False) as conn:
            conn.execute(
                "INSERT INTO background_jobs (job_id, tenant_id, job_type, payload, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'queued', datetime('now'), datetime('now'))",
                (job_id, tenant_id, job_type, json.dumps(payload or {})),
            )
            conn.commit()
        return job_id

    def get_job(self, job_id: str, tenant_id: str) -> dict[str, Any] | None:
        with open_sqlite(self.db_path, row_factory=True, check_same_thread=False) as conn:
            row = conn.execute("SELECT * FROM background_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        if row["tenant_id"] != tenant_id:
            raise PermissionError(f"Cross-tenant job access denied for '{tenant_id}'.")
        d = dict(row)
        d["payload"] = json.loads(d["payload"])
        d["result"] = json.loads(d["result"]) if d["result"] else None
        return d

    def simulate_crash_mid_job(self, job_id: str, completed_batches: int = 4, total_batches: int = 10) -> None:
        with self._lock, open_sqlite(self.db_path, check_same_thread=False) as conn:
            conn.execute(
                "UPDATE background_jobs SET status='running', progress_batches=?, total_batches=?, updated_at=datetime('now') WHERE job_id=?",
                (completed_batches, total_batches, job_id),
            )
            conn.commit()

    def process_next_pending(self, *, blackboard_dir: Path | None = None) -> str | None:
        """Claim and execute any queued or interrupted ('running') job."""
        with self._lock, open_sqlite(self.db_path, row_factory=True, check_same_thread=False) as conn:
            row = conn.execute(
                "SELECT * FROM background_jobs WHERE status IN ('queued', 'running') ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            job_id = row["job_id"]
            conn.execute(
                "UPDATE background_jobs SET status='running', updated_at=datetime('now') WHERE job_id=?",
                (job_id,),
            )
            conn.commit()

        report = LeadOrchestrator(config=self.config, blackboard_dir=blackboard_dir).run_full_audit()

        with self._lock, open_sqlite(self.db_path, check_same_thread=False) as conn:
            conn.execute(
                "UPDATE background_jobs SET status='completed', progress_batches=?, total_batches=?, "
                "result=?, updated_at=datetime('now') WHERE job_id=?",
                (report["batches"], report["batches"], json.dumps(report), job_id),
            )
            conn.commit()
        return job_id
