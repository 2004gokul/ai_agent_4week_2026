"""Write tool for drafting customer operational emails into outbox/."""

from __future__ import annotations

import json
import re
import hashlib
import os
import tempfile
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
    digest = hashlib.sha256(json.dumps([to, subject, body]).encode()).hexdigest()[:24]
    path = target_dir / f"{slug}_{digest}.json"
    payload = {
        "to": to,
        "subject": subject,
        "body": body,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if not path.exists():
        fd, temp_path = tempfile.mkstemp(dir=target_dir, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, path)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
    return {"saved_path": str(path), "to": to, "subject": subject}
