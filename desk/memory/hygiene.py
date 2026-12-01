"""Tool-result hygiene: offload large tool payloads to temp files with compact handles."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def sanitize_tool_output(
    tool_name: str,
    payload: Any,
    *,
    offload_dir: Path,
    max_inline_chars: int = 800,
) -> dict[str, Any]:
    """Return payload inline if small, else offload full JSON to disk and return handle + summary."""
    raw = payload if isinstance(payload, str) else json.dumps(payload, indent=2)
    if len(raw) <= max_inline_chars:
        return {"offloaded": False, "data": payload}

    offload_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
    path = offload_dir / f"{tool_name}_{digest}.json"
    path.write_text(raw, encoding="utf-8")

    summary: dict[str, Any] = {
        "offloaded": True,
        "tool_name": tool_name,
        "handle": str(path),
        "bytes": len(raw.encode("utf-8")),
        "preview": raw[:280] + "...",
    }
    if isinstance(payload, list):
        summary["item_count"] = len(payload)
    elif isinstance(payload, dict):
        summary["keys"] = list(payload.keys())[:10]
    return summary
