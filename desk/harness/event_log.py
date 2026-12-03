"""Durable JSONL session event log supporting crash recovery via `desk resume <id>`."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class DurableEventLog:
    """Append-only sessions/<id>.jsonl log for crash-safe step resumption."""

    def __init__(self, session_id: str, sessions_dir: Path) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
            raise ValueError("Invalid session ID.")
        self.session_id = session_id
        self.sessions_dir = sessions_dir
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.sessions_dir / f"{session_id}.jsonl"

    def append(self, event_type: str, data: dict[str, Any]) -> None:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "session_id": self.session_id,
            "event": event_type,
            "data": data,
        }
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def read_events(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        events: list[dict[str, Any]] = []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if line.strip():
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    if i != len(lines) - 1:
                        raise
        return events

    def reconstruct_state(self) -> dict[str, Any]:
        events = self.read_events()
        if not events:
            raise FileNotFoundError(f"No session log found for '{self.session_id}'")
        goal = ""
        completed_steps: list[int] = []
        tool_results: list[dict[str, Any]] = []
        finished = False
        final_answer = None
        for ev in events:
            et = ev["event"]
            d = ev["data"]
            if et == "run_started":
                goal = d["goal"]
            elif et == "step_completed":
                completed_steps.append(int(d["step"]))
            elif et == "tool_result":
                tool_results.append(d)
            elif et == "run_finished":
                finished = True
                final_answer = d.get("answer")
        return {
            "session_id": self.session_id,
            "goal": goal,
            "last_completed_step": max(completed_steps) if completed_steps else 0,
            "completed_steps": completed_steps,
            "tool_results": tool_results,
            "finished": finished,
            "final_answer": final_answer,
        }
