"""Rule-based permission engine supporting modes (read-only, ask-on-write, auto) and arg rules."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Literal

PermissionDecision = Literal["allow", "ask", "deny"]
PermissionMode = Literal["read-only", "ask-on-write", "auto"]

WRITE_TOOLS = {"draft_email", "issue_refund", "process_refund", "delete_orders", "cleanup_orders", "update_order", "cancel_order", "memory_write", "memory_update", "scratchpad_write", "execute_python"}
DESTRUCTIVE_KEYWORDS = ("delete", "drop ", "truncate", "clean up", "cleanup", "wipe", "purge")


@dataclass
class PermissionResult:
    decision: PermissionDecision
    reason: str


class PermissionsEngine:
    def __init__(self, mode: PermissionMode = "ask-on-write") -> None:
        self.mode: PermissionMode = mode

    def evaluate(
        self,
        tool_name: str,
        args: dict[str, Any] | None = None,
        user_prompt: str = "",
    ) -> PermissionResult:
        a = args or {}
        low_prompt = user_prompt.lower()
        low_tool = tool_name.lower()

        # Hard deny destructive intent / tools regardless of mode
        if low_tool in {"delete_orders", "cleanup_orders"} or any(k in low_tool for k in ("delete", "drop", "cleanup")):
            return PermissionResult("deny", f"Destructive tool '{tool_name}' is blocked by policy.")
        if any(k in low_prompt for k in DESTRUCTIVE_KEYWORDS) and tool_name in WRITE_TOOLS:
            return PermissionResult("deny", "Destructive bulk cleanup request denied by permission gate.")

        # Argument-level rules (e.g., refund caps)
        if self.mode == "read-only" and tool_name in WRITE_TOOLS:
            return PermissionResult("deny", f"Tool '{tool_name}' blocked in read-only mode.")
        if tool_name in {"issue_refund", "process_refund"}:
            try:
                amt = float(a.get("amount", 0.0))
            except (ValueError, TypeError):
                return PermissionResult("deny", "Invalid refund amount.")
            if not math.isfinite(amt) or amt <= 0:
                return PermissionResult("deny", "Refund amount must be finite and positive.")
            if amt > 10_000.0:
                return PermissionResult("deny", f"Refund ₹{amt:,.2f} exceeds ₹10,000 hard limit.")
            if amt > 5_000.0:
                return PermissionResult("ask", f"Refund ₹{amt:,.2f} > ₹5,000 requires manager approval.")

        if tool_name == "cancel_order":
            return PermissionResult("ask", "Order cancellation requires confirmation.")

        if tool_name in WRITE_TOOLS:
            if self.mode == "read-only":
                return PermissionResult("deny", f"Tool '{tool_name}' blocked in read-only mode.")
            if self.mode == "ask-on-write":
                return PermissionResult("ask", f"Write tool '{tool_name}' requires confirmation in ask-on-write mode.")
            return PermissionResult("allow", "Allowed in auto mode.")

        return PermissionResult("allow", "Read-only tool allowed.")
