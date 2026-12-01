"""Write tool for drafting customer operational emails into outbox/."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from desk.config import DeskConfig


def draft_email(
    to: str,
    subject: str,
    body: str,
    *,
    outbox_dir: Path | None = None,
) -> dict[str, Any]:
    target_dir = outbox_dir or DeskConfig.from_env().outbox_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", subject.lower()).strip("_")[:48] or "draft"
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    existing = len(list(target_dir.glob("*.json"))) + 1
    path = target_dir / f"{existing:03d}_{ts}_{slug}.json"
    payload = {
        "to": to,
        "subject": subject,
        "body": body,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"saved_path": str(path), "to": to, "subject": subject}
