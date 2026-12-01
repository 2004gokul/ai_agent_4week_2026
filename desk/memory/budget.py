"""Per-step token budget meter and static-prefix prompt-caching accounting."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from desk.llm import count_tokens


@dataclass
class StepBudgetBreakdown:
    step: int
    system_tokens: int
    tool_schema_tokens: int
    history_tokens: int
    tool_output_tokens: int
    total_input_tokens: int
    cached_prefix_tokens: int
    billable_equiv_tokens: float
    estimated_cost_usd: float


class BudgetMeter:
    """Measures exact token breakdown per step and tracks static prefix cache hits."""

    def __init__(self, input_rate_per_1m: float = 0.15, cache_discount: float = 0.90) -> None:
        self.input_rate_per_1m = input_rate_per_1m
        self.cache_discount = cache_discount
        self._last_prefix: str | None = None
        self.history: list[StepBudgetBreakdown] = []

    def measure_step(
        self,
        step: int,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]],
    ) -> StepBudgetBreakdown:
        sys_tokens = sum(count_tokens(str(m.get("content") or "")) for m in messages if m.get("role") == "system")
        tool_tokens = count_tokens(json.dumps(tool_schemas)) if tool_schemas else 0
        tool_out_tokens = sum(count_tokens(str(m.get("content") or "")) for m in messages if m.get("role") == "tool")
        hist_tokens = sum(
            count_tokens(str(m.get("content") or ""))
            for m in messages
            if m.get("role") in {"user", "assistant"}
        )

        prefix_str = json.dumps(
            {
                "sys": [m.get("content") for m in messages if m.get("role") == "system"][:1],
                "tools": tool_schemas,
            },
            sort_keys=True,
        )
        prefix_tokens = sys_tokens + tool_tokens
        cached = prefix_tokens if (self._last_prefix == prefix_str and prefix_tokens > 0) else 0
        self._last_prefix = prefix_str

        total = sys_tokens + tool_tokens + hist_tokens + tool_out_tokens
        uncached = total - cached
        billable_equiv = uncached + cached * (1.0 - self.cache_discount)
        cost = round((billable_equiv / 1_000_000.0) * self.input_rate_per_1m, 8)

        entry = StepBudgetBreakdown(
            step=step,
            system_tokens=sys_tokens,
            tool_schema_tokens=tool_tokens,
            history_tokens=hist_tokens,
            tool_output_tokens=tool_out_tokens,
            total_input_tokens=total,
            cached_prefix_tokens=cached,
            billable_equiv_tokens=round(billable_equiv, 2),
            estimated_cost_usd=cost,
        )
        self.history.append(entry)
        return entry
