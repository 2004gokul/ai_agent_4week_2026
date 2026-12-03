"""Lifecycle hooks: pre-tool, post-tool, and on-stop callbacks."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from desk.security.pii import redact_pii_obj


@dataclass
class HookContext:
    tool_name: str
    arguments: dict[str, Any]
    result: Any = None
    trace: list[dict[str, Any]] = field(default_factory=list)


class HookManager:
    def __init__(self, audit_log_path: Path | None = None) -> None:
        self.audit_log_path = audit_log_path
        self.pre_tool_hooks: list[Callable[[HookContext], tuple[bool, str]]] = []
        self.post_tool_hooks: list[Callable[[HookContext], None]] = []
        self.on_stop_hooks: list[Callable[[list[dict[str, Any]]], tuple[bool, str]]] = []
        self.audit_events: list[dict[str, Any]] = []

    def register_default_hooks(self) -> None:
        def _audit_post(ctx: HookContext) -> None:
            evt = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "tool": ctx.tool_name,
                "args": redact_pii_obj(ctx.arguments),
                "ok": getattr(ctx.result, "ok", True),
            }
            self.audit_events.append(evt)
            if self.audit_log_path is not None:
                self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.audit_log_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(evt) + "\n")

        def _verify_before_finish(trace: list[dict[str, Any]]) -> tuple[bool, str]:
            tools_used = [t.get("tool_name") for t in trace]
            if "draft_email" in tools_used and ("check_stock" not in tools_used or "search_policies" not in tools_used):
                return False, "Verification check failed: draft_email called without prior stock/policy check."
            return True, "Verified."

        self.post_tool_hooks.append(_audit_post)
        self.on_stop_hooks.append(_verify_before_finish)

    def run_pre_tool(self, ctx: HookContext) -> tuple[bool, str]:
        for fn in self.pre_tool_hooks:
            ok, reason = fn(ctx)
            if not ok:
                return False, reason
        return True, "ok"

    def run_post_tool(self, ctx: HookContext) -> None:
        for fn in self.post_tool_hooks:
            fn(ctx)

    def run_on_stop(self, trace: list[dict[str, Any]]) -> tuple[bool, str]:
        for fn in self.on_stop_hooks:
            ok, reason = fn(trace)
            if not ok:
                return False, reason
        return True, "ok"
