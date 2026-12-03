"""Restart-safe SQLite-backed background worker queue for long-running audits."""

from __future__ import annotations

import json
import threading
import uuid
import time
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

from desk.agents.orchestrator import LeadOrchestrator
from desk.config import DeskConfig
from desk.state import open_state as open_sqlite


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
                    ,lease_owner TEXT
                    ,lease_until REAL NOT NULL DEFAULT 0
                    ,attempts INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.commit()
            if not os.getenv("DESK_STATE_DATABASE_URL"):
                cols = {r[1] for r in conn.execute("PRAGMA table_info(background_jobs)").fetchall()}
                for name, spec in [("lease_owner", "TEXT"), ("lease_until", "REAL NOT NULL DEFAULT 0"), ("attempts", "INTEGER NOT NULL DEFAULT 0")]:
                    if name not in cols:
                        conn.execute(f"ALTER TABLE background_jobs ADD COLUMN {name} {spec}")
                conn.commit()
            conn.execute("CREATE TABLE IF NOT EXISTS job_events (job_id TEXT NOT NULL, seq INTEGER NOT NULL, event TEXT NOT NULL, PRIMARY KEY(job_id, seq))")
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
        """Atomically lease one job; reclaim only expired workers, never live jobs."""
        owner = uuid.uuid4().hex
        with self._lock, open_sqlite(self.db_path, row_factory=True, check_same_thread=False) as conn:
            conn.execute("BEGIN IMMEDIATE")
            suffix = " FOR UPDATE SKIP LOCKED" if os.getenv("DESK_STATE_DATABASE_URL") else ""
            row = conn.execute(
                "SELECT * FROM background_jobs WHERE status='queued' OR (status='running' AND lease_until < ?) ORDER BY created_at ASC LIMIT 1" + suffix,
                (time.time(),),
            ).fetchone()
            if row is None:
                return None
            job_id = row["job_id"]
            conn.execute(
                "UPDATE background_jobs SET status='running', lease_owner=?, lease_until=?, attempts=attempts+1, updated_at=datetime('now') WHERE job_id=?",
                (owner, time.time() + 30, job_id),
            )
            conn.commit()

        stop = threading.Event()

        def heartbeat():
            while not stop.wait(5):
                with open_sqlite(self.db_path) as conn:
                    conn.execute("UPDATE background_jobs SET lease_until=? WHERE job_id=? AND lease_owner=?", (time.time()+30, job_id, owner))
                    conn.commit()

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        workspace = (blackboard_dir or self.db_path.parent / "jobs") / row["tenant_id"] / job_id
        workspace.mkdir(parents=True, exist_ok=True)
        try:
            if row["job_type"] != "full_audit":
                raise ValueError("Unsupported job type.")
            cfg = self.config
            tenant_root = cfg.data_dir / "tenants" / row["tenant_id"]
            if os.getenv("DESK_ENV") == "production":
                if not (tenant_root / "orders.db").is_file():
                    raise PermissionError("Tenant operational dataset has not been provisioned.")
                cfg = replace(cfg, db_path=tenant_root / "orders.db", catalog_path=tenant_root / "catalog.csv", policies_dir=tenant_root / "policies")
            report = LeadOrchestrator(config=cfg, blackboard_dir=workspace).run_full_audit()
        except Exception as exc:
            with open_sqlite(self.db_path) as conn:
                status = "failed" if row["attempts"] >= 2 else "queued"
                conn.execute("UPDATE background_jobs SET status=?, lease_until=0, result=? WHERE job_id=? AND lease_owner=?", (status, json.dumps({"error": type(exc).__name__}), job_id, owner))
                conn.commit()
            return job_id
        finally:
            stop.set()
            thread.join(timeout=1)

        with self._lock, open_sqlite(self.db_path, check_same_thread=False) as conn:
            conn.execute(
                "UPDATE background_jobs SET status='completed', progress_batches=?, total_batches=?, "
                "result=?, lease_until=0, updated_at=datetime('now') WHERE job_id=? AND lease_owner=?",
                (report["batches"], report["batches"], json.dumps(report), job_id, owner),
            )
            conn.commit()
        return job_id

    def events(self, job_id: str, tenant_id: str):
        job = self.get_job(job_id, tenant_id)
        if job is None:
            raise KeyError("Unknown job.")
        # Durable status snapshots are reconnectable and don't depend on a worker connection.
        return {k: job[k] for k in ("job_id", "status", "progress_batches", "total_batches", "updated_at")}
