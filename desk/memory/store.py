"""Working scratchpad (notes.md) and persistent per-customer long-term memory store."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class Scratchpad:
    """Session working memory backed by notes.md."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> str:
        return self.path.read_text(encoding="utf-8") if self.path.exists() else ""

    def append(self, note: str) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.path.open("a", encoding="utf-8") as f:
            f.write(f"- [{ts}] {note.strip()}\n")
        return self.path

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()


class CustomerMemoryStore:
    """Cross-session persistent per-customer facts & preferences (read/write/update)."""

    def __init__(self, memory_dir: Path) -> None:
        self.memory_dir = memory_dir
        self.memory_dir.mkdir(parents=True, exist_ok=True)

    def _customer_file(self, customer: str) -> Path:
        slug = re.sub(r"[^a-z0-9]+", "_", customer.strip().lower()).strip("_") or "unknown"
        return self.memory_dir / f"{slug}.json"

    def read(self, customer: str) -> dict[str, Any]:
        p = self._customer_file(customer)
        if not p.exists():
            return {"customer": customer, "preferences": {}, "notes": [], "updated_at": None}
        return json.loads(p.read_text(encoding="utf-8"))

    def write(self, customer: str, preferences: dict[str, Any] | None = None, note: str | None = None) -> dict[str, Any]:
        record = self.read(customer)
        record["customer"] = customer
        if preferences:
            record["preferences"].update(preferences)
        if note:
            record["notes"].append(note)
        record["updated_at"] = datetime.now(timezone.utc).isoformat()
        self._customer_file(customer).write_text(json.dumps(record, indent=2), encoding="utf-8")
        return record

    def update(self, customer: str, key: str, value: Any) -> dict[str, Any]:
        return self.write(customer, preferences={key: value})
