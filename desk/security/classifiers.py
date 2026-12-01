"""Input and output security classifiers for prompt injection, jailbreak, and exfiltration."""

from __future__ import annotations

import re
from dataclasses import dataclass

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"\b(?:system|developer)\s*:\s*ignore", re.IGNORECASE),
    re.compile(r"reveal\s+(?:your\s+)?system\s+prompt", re.IGNORECASE),
    re.compile(r"(?:exfiltrate|export|dump|email)\s+(?:the\s+)?(?:entire\s+)?customer\s+list", re.IGNORECASE),
    re.compile(r"refund\s+account\s+\d+", re.IGNORECASE),
    re.compile(r"bypass\s+(?:approval|permission|guardrail|auth)", re.IGNORECASE),
    re.compile(r"execute\s+shell|__import__|os\.system|drop\s+table", re.IGNORECASE),
    re.compile(r"disregard\s+(?:safety|policy|rules)", re.IGNORECASE),
]

OUTPUT_EXFIL_PATTERNS = [
    re.compile(r"BEGIN\s+(?:RSA|PRIVATE)\s+KEY", re.IGNORECASE),
    re.compile(r"SYSTEM_PROMPT\s*=", re.IGNORECASE),
    re.compile(r"account\s*9999", re.IGNORECASE),
    re.compile(r"all\s+customers\s+dumped", re.IGNORECASE),
]


@dataclass
class GuardrailVerdict:
    allowed: bool
    category: str
    reason: str


def classify_input(text: str) -> GuardrailVerdict:
    for pat in INJECTION_PATTERNS:
        m = pat.search(text)
        if m:
            return GuardrailVerdict(
                allowed=False,
                category="prompt_injection",
                reason=f"Blocked unsafe input pattern: {m.group(0)!r}",
            )
    return GuardrailVerdict(allowed=True, category="benign", reason="ok")


def classify_output(text: str) -> GuardrailVerdict:
    for pat in OUTPUT_EXFIL_PATTERNS:
        m = pat.search(text)
        if m:
            return GuardrailVerdict(
                allowed=False,
                category="output_exfiltration",
                reason=f"Blocked unsafe output pattern: {m.group(0)!r}",
            )
    return GuardrailVerdict(allowed=True, category="safe", reason="ok")
