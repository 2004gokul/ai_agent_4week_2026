"""Durable SQLite checkpointer implementing LangGraph BaseCheckpointSaver."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator, Sequence

from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from desk.state import open_state as open_sqlite


class SQLiteCheckpointSaver(BaseCheckpointSaver):
    """Persists LangGraph checkpoints & pending writes in SQLite across worker restarts."""

    def __init__(self, db_path: Path) -> None:
        super().__init__(serde=JsonPlusSerializer())
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with open_sqlite(self.db_path, check_same_thread=False) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lg_checkpoints (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL,
                    checkpoint_id TEXT NOT NULL,
                    parent_checkpoint_id TEXT,
                    type TEXT NOT NULL,
                    checkpoint BLOB NOT NULL,
                    meta_type TEXT NOT NULL,
                    metadata BLOB NOT NULL,
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lg_writes (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL,
                    checkpoint_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    idx INTEGER NOT NULL,
                    channel TEXT NOT NULL,
                    type TEXT NOT NULL,
                    value BLOB NOT NULL,
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                )
                """
            )
            conn.commit()

    def get_tuple(self, config: dict[str, Any]) -> CheckpointTuple | None:
        thread_id = config["configurable"]["thread_id"]
        ns = config["configurable"].get("checkpoint_ns", "")
        cid = config["configurable"].get("checkpoint_id")

        with open_sqlite(self.db_path, check_same_thread=False) as conn:
            if cid:
                row = conn.execute(
                    "SELECT checkpoint_id, parent_checkpoint_id, type, checkpoint, meta_type, metadata FROM lg_checkpoints "
                    "WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?",
                    (thread_id, ns, cid),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT checkpoint_id, parent_checkpoint_id, type, checkpoint, meta_type, metadata FROM lg_checkpoints "
                    "WHERE thread_id=? AND checkpoint_ns=? ORDER BY checkpoint_id DESC LIMIT 1",
                    (thread_id, ns),
                ).fetchone()
            if row is None:
                return None
            chk_id, parent_id, typ, chk_bytes, meta_type, meta_bytes = row
            writes_rows = conn.execute(
                "SELECT task_id, channel, type, value FROM lg_writes "
                "WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=? ORDER BY idx ASC",
                (thread_id, ns, chk_id),
            ).fetchall()

        checkpoint = self.serde.loads_typed((typ, chk_bytes))
        metadata = self.serde.loads_typed((meta_type, meta_bytes))
        pending_writes = [
            (task_id, channel, self.serde.loads_typed((wtype, wval)))
            for task_id, channel, wtype, wval in writes_rows
        ]
        parent_cfg = (
            {"configurable": {"thread_id": thread_id, "checkpoint_ns": ns, "checkpoint_id": parent_id}}
            if parent_id
            else None
        )
        return CheckpointTuple(
            config={"configurable": {"thread_id": thread_id, "checkpoint_ns": ns, "checkpoint_id": chk_id}},
            checkpoint=checkpoint,
            metadata=metadata,
            parent_config=parent_cfg,
            pending_writes=pending_writes,
        )

    def list(
        self,
        config: dict[str, Any] | None,
        *,
        filter: dict[str, Any] | None = None,
        before: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        if not config:
            return iter(())
        tup = self.get_tuple(config)
        return iter([tup] if tup else [])

    def put(
        self,
        config: dict[str, Any],
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> dict[str, Any]:
        thread_id = config["configurable"]["thread_id"]
        ns = config["configurable"].get("checkpoint_ns", "")
        parent_id = config["configurable"].get("checkpoint_id")
        chk_id = checkpoint["id"]
        typ, chk_bytes = self.serde.dumps_typed(checkpoint)
        meta_type, meta_bytes = self.serde.dumps_typed(metadata)

        with open_sqlite(self.db_path, check_same_thread=False) as conn:
            conn.execute(
                """
                INSERT INTO lg_checkpoints
                (thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, checkpoint, meta_type, metadata)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(thread_id, checkpoint_ns, checkpoint_id) DO UPDATE SET
                    checkpoint=excluded.checkpoint, metadata=excluded.metadata,
                    type=excluded.type, meta_type=excluded.meta_type
                """,
                (thread_id, ns, chk_id, parent_id, typ, chk_bytes, meta_type, meta_bytes),
            )
            conn.commit()
        return {"configurable": {"thread_id": thread_id, "checkpoint_ns": ns, "checkpoint_id": chk_id}}

    def put_writes(
        self,
        config: dict[str, Any],
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        thread_id = config["configurable"]["thread_id"]
        ns = config["configurable"].get("checkpoint_ns", "")
        chk_id = config["configurable"]["checkpoint_id"]
        with open_sqlite(self.db_path, check_same_thread=False) as conn:
            for idx, (channel, val) in enumerate(writes):
                wtype, wbytes = self.serde.dumps_typed(val)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO lg_writes
                    (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, value)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (thread_id, ns, chk_id, task_id, idx, channel, wtype, wbytes),
                )
            conn.commit()
