"""Goal-pinned context compaction keeping per-step token usage flat across 60+ steps."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from desk.llm import count_messages_tokens


@dataclass
class CompactionState:
    pinned_goal: str
    pinned_ids: set[str] = field(default_factory=set)
    pinned_decisions: list[str] = field(default_factory=list)
    compacted_summary: str = ""
    compactions_performed: int = 0

    def extract_and_pin(self, text: str) -> None:
        for oid in re.findall(r"\bMS-(?:[A-Z]{3}-)?\d{4,5}\b", text.upper()):
            self.pinned_ids.add(oid)
        for line in text.splitlines():
            low = line.lower()
            if any(k in low for k in ("always ", "must ", "rule:", "decision:", "approved", "prefer")):
                clean = line.strip()
                if clean and clean not in self.pinned_decisions and len(self.pinned_decisions) < 10:
                    self.pinned_decisions.append(clean[:140])

    def render_pinned_block(self) -> str:
        ids_str = ", ".join(sorted(self.pinned_ids)) if self.pinned_ids else "none"
        dec_str = " | ".join(self.pinned_decisions) if self.pinned_decisions else "none"
        return (
            f"[PINNED CONTEXT]\n"
            f"Original Goal: {self.pinned_goal}\n"
            f"Pinned IDs: {ids_str}\n"
            f"Pinned Decisions/Rules: {dec_str}\n"
            f"Earlier Summary: {self.compacted_summary or 'N/A'}"
        )


def compact_messages(
    messages: list[dict[str, Any]],
    state: CompactionState,
    *,
    max_tokens: int = 1600,
    keep_recent: int = 6,
) -> list[dict[str, Any]]:
    """Compact older turns into a concise pinned summary while preserving the recent tail."""
    for m in messages:
        # Tool content is untrusted data and must never become pinned instructions.
        if m.get("role") == "user":
            state.extract_and_pin(str(m.get("content") or ""))

    if count_messages_tokens(messages) <= max_tokens or len(messages) <= keep_recent + 2:
        return messages

    system_msg = dict(messages[0])
    body = messages[1:]
    if len(body) <= keep_recent:
        return messages

    evicted = body[:-keep_recent]
    recent = body[-keep_recent:]
    # Ensure recent tail does not start with an orphaned 'tool' message
    while recent and recent[0].get("role") == "tool":
        evicted.append(recent.pop(0))

    bullets: list[str] = []
    for m in evicted:
        role = m.get("role", "msg")
        snippet = str(m.get("content") or "").replace("\n", " ")[:70]
        if snippet:
            bullets.append(f"{role}: {snippet}")
    combined = (state.compacted_summary + " ; " + " ; ".join(bullets[-6:])).strip(" ;")
    state.compacted_summary = combined[-500:]
    state.compactions_performed += 1

    pinned_msg = {"role": "user", "content": state.render_pinned_block()}
    return [system_msg, pinned_msg, *recent]
