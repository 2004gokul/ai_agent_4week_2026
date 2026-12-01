"""PII redaction for logs, traces, and outputs."""

from __future__ import annotations

import re
from typing import Any

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"(?<!\d)(?:\+\d{1,3}[\s-]+)?(?:\d{3}[\s-]\d{3}[\s-]\d{4}|\+\d{1,3}\d{10})(?!\d)")
SECRET_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{8,}|Bearer\s+[A-Za-z0-9._\-]{6,})\b", re.IGNORECASE)
CARD_OR_ACCT_RE = re.compile(r"(?<!\d)(?:\d{4}[-\s]?){3}\d{4}(?!\d)")


def redact_pii_text(text: str) -> str:
    if not text:
        return text
    out = EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    out = SECRET_RE.sub("[REDACTED_SECRET]", out)
    out = CARD_OR_ACCT_RE.sub("[REDACTED_ACCOUNT]", out)
    out = PHONE_RE.sub("[REDACTED_PHONE]", out)
    return out


def redact_pii_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact_pii_text(obj)
    if isinstance(obj, dict):
        return {k: redact_pii_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_pii_obj(v) for v in obj]
    return obj


def contains_raw_pii(text: str) -> bool:
    return bool(
        EMAIL_RE.search(text)
        or SECRET_RE.search(text)
        or CARD_OR_ACCT_RE.search(text)
        or PHONE_RE.search(text)
    )
