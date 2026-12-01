"""Shared file-backed blackboard for multi-agent artifacts."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any


class Blackboard:
    """Thread-safe JSON artifact blackboard isolating large payloads from orchestrator context."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def write_artifact(self, key: str, payload: Any) -> Path:
        safe = "".join(c if c.isalnum() or c in {"-", "_"} else "_" for c in key)
        path = self.root_dir / f"{safe}.json"
        with self._lock:
            path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return path

    def read_artifact(self, key: str) -> Any:
        safe = "".join(c if c.isalnum() or c in {"-", "_"} else "_" for c in key)
        path = self.root_dir / f"{safe}.json"
        if not path.exists():
            raise FileNotFoundError(f"Blackboard artifact not found: {key}")
        return json.loads(path.read_text(encoding="utf-8"))
