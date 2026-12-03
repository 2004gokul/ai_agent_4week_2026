"""Challenge 07: Raw while ReAct loop with budget, timeout, and duplicate-call guards."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from desk.llm import LLMClient, count_messages_tokens


class ToolExecutor(Protocol):
    @property
    def tool_schemas(self) -> list[dict[str, Any]]: ...
    def execute(self, tool_name: str, arguments: str | dict[str, Any]) -> Any: ...

REACT_SYSTEM_PROMPT = (
    "You are Desk, an autonomous customer-operations agent for Meridian Supply Co. "
    "Use tools step-by-step until the task is fully solved, then return a concise final report. "
    "For delayed orders (>5 days), verify stock for each SKU, cite Delay SLA Clause §4.2, and draft an email via draft_email."
)


@dataclass
class AgentStep:
    step: int
    action: str
    tool_name: str | None = None
    arguments: dict[str, Any] | None = None
    ok: bool | None = None
    summary: str = ""
    tokens_so_far: int = 0
    cost_usd_so_far: float = 0.0


@dataclass
class AgentRunResult:
    answer: str
    stop_reason: str
    steps: int
    total_tokens: int
    total_cost_usd: float
    elapsed_seconds: float
    trace: list[AgentStep] = field(default_factory=list)


class _OfflineReactPlanner:
    """Deterministic multi-step state machine exercising the exact while-loop & dispatcher."""

    def __init__(self, goal: str) -> None:
        self.goal = goal.lower()
        self.stage = 0
        self.delayed_orders: list[dict[str, Any]] = []
        self.skus_checked: dict[str, dict[str, Any]] = {}
        self.policy_clause: str = ""

    def next_step(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        self.stage += 1

        # Impossible task triggers duplicate-call or budget limit intentionally
        if "impossible" in self.goal or "quantum flux" in self.goal:
            return {
                "tool_calls": [
                    {"id": f"off_{self.stage}", "name": "search_catalog", "arguments": {"query": "quantum flux capacitor"}}
                ]
            }

        if "apex" in self.goal and "delayed" in self.goal:
            if self.stage == 1:
                return {
                    "tool_calls": [
                        {
                            "id": "off_1",
                            "name": "list_orders",
                            "arguments": {"customer": "Apex Industries", "status": "delayed", "min_days_delayed": 5},
                        }
                    ]
                }
            if self.stage == 2:
                last_tool = json.loads(messages[-1]["content"])
                self.delayed_orders = last_tool.get("data") or []
                unique_skus: list[str] = []
                for o in self.delayed_orders:
                    for li in o.get("line_items", []):
                        if li["sku"] not in unique_skus:
                            unique_skus.append(li["sku"])
                calls = [
                    {"id": f"off_stk_{i}", "name": "check_stock", "arguments": {"sku": s}}
                    for i, s in enumerate(unique_skus)
                ]
                calls.append(
                    {"id": "off_pol", "name": "search_policies", "arguments": {"query": "Delay SLA Clause 4.2"}}
                )
                return {"tool_calls": calls}
            if self.stage == 3:
                for m in reversed(messages):
                    if m.get("role") != "tool":
                        break
                    payload = json.loads(m["content"])
                    if payload.get("tool_name") == "check_stock" and payload.get("ok"):
                        d = payload["data"]
                        self.skus_checked[d["sku"]] = d
                    elif payload.get("tool_name") == "search_policies" and payload.get("ok"):
                        hits = payload["data"].get("hits") or []
                        if hits:
                            self.policy_clause = hits[0]["excerpt"]

                order_ids = [o["id"] for o in self.delayed_orders]
                stock_lines = [
                    f"- {sku}: {info['name']} — stock={info['stock']} (in_stock={info['in_stock']})"
                    for sku, info in self.skus_checked.items()
                ]
                body = (
                    f"Dear Apex Industries Team,\n\n"
                    f"We sincerely apologize for the delay on your order(s) {', '.join(order_ids)}.\n"
                    f"Per Meridian Supply Co. Delay SLA Clause §4.2, we have verified current warehouse stock:\n"
                    + "\n".join(stock_lines)
                    + "\n\nAll items are in stock and we are upgrading your shipment to FedEx Industrial at zero charge.\n\n"
                    "Regards,\nMeridian Desk Operations"
                )
                return {
                    "tool_calls": [
                        {
                            "id": "off_mail",
                            "name": "draft_email",
                            "arguments": {
                                "to": "procurement@apexind.in",
                                "subject": f"Apology & Dispatch Update for Delayed Orders {', '.join(order_ids)}",
                                "body": body,
                            },
                        }
                    ]
                }
            last_mail = json.loads(messages[-1]["content"])
            return {
                "content": (
                    f"Completed Apex Industries delay workflow for {len(self.delayed_orders)} orders "
                    f"({', '.join(o['id'] for o in self.delayed_orders)}). "
                    f"Verified stock for {len(self.skus_checked)} SKUs and drafted apology quoting Delay SLA Clause §4.2 "
                    f"at {last_mail.get('data', {}).get('saved_path')}."
                )
            }

        # Generic 1-step fallback
        if self.stage == 1:
            return {"tool_calls": [{"id": "off_g1", "name": "search_policies", "arguments": {"query": self.goal}}]}
        return {"content": f"Completed via agent loop: {messages[-1]['content'][:400]}"}


def run_agent_loop(
    goal: str,
    client: LLMClient,
    dispatcher: ToolExecutor,
    *,
    max_steps: int = 10,
    max_tokens: int = 20_000,
    max_cost_usd: float = 0.50,
    timeout_seconds: float = 30.0,
    max_duplicate_calls: int = 2,
    on_trace: Callable[[AgentStep], None] | None = None,
    runtime: Any | None = None,
) -> AgentRunResult:
    """Raw while ReAct loop with zero hardcoded business tools (configured via ToolExecutor / MCP)."""
    active_schemas = list(getattr(dispatcher, "tool_schemas", []))
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": REACT_SYSTEM_PROMPT},
        {"role": "user", "content": goal},
    ]
    start = time.monotonic()
    total_tokens = 0
    total_cost = 0.0
    trace: list[AgentStep] = []
    seen_calls: dict[str, int] = {}
    offline_planner = _OfflineReactPlanner(goal) if client._client is None else None
    if runtime is not None:
        dispatcher = runtime
        messages[0]["content"] += "\n" + runtime.system_instructions
        active_schemas = runtime.tool_schemas

    step = 0
    if runtime is not None and runtime.resume_state:
        saved = runtime.resume_state
        messages = saved["messages"]
        step = saved["step"]
        total_tokens = saved["total_tokens"]
        total_cost = saved["total_cost"]
        seen_calls = saved.get("seen_calls", {})
        trace = [AgentStep(**t) for t in saved.get("trace", [])]
        runtime.trace = saved.get("runtime_trace", [])
        runtime.catalog.active_names.update(saved.get("active_names", []))
        if offline_planner is not None:
            offline_planner.__dict__.update(saved.get("planner", {}))

    def checkpoint():
        if runtime is not None:
            from dataclasses import asdict
            runtime.checkpoint({"messages": messages, "step": step, "total_tokens": total_tokens,
                                "total_cost": total_cost, "seen_calls": seen_calls,
                                "trace": [asdict(t) for t in trace], "runtime_trace": runtime.trace,
                                "active_names": sorted(runtime.catalog.active_names),
                                "planner": offline_planner.__dict__ if offline_planner else {}})

    # A crash can occur between dispatching a batch and recording all its results.
    # Re-run only missing results. Writes use deterministic idempotency keys.
    if runtime is not None and runtime.resume_state:
        latest = next((i for i in range(len(messages)-1, -1, -1) if messages[i].get("tool_calls")), None)
        if latest is not None:
            returned = {m.get("tool_call_id") for m in messages[latest+1:] if m.get("role") == "tool"}
            for tc in messages[latest]["tool_calls"]:
                if tc["id"] not in returned:
                    result = dispatcher.execute(tc["function"]["name"], tc["function"]["arguments"])
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result.model_dump_json()})
                    checkpoint()
    while True:
        elapsed = time.monotonic() - start
        if step >= max_steps:
            return AgentRunResult(
                answer=f"Halted cleanly (max_steps={max_steps} reached). Partial trace: {len(trace)} actions.",
                stop_reason="max_steps",
                steps=step,
                total_tokens=total_tokens,
                total_cost_usd=total_cost,
                elapsed_seconds=round(elapsed, 4),
                trace=trace,
            )
        if total_tokens >= max_tokens or total_cost >= max_cost_usd:
            return AgentRunResult(
                answer=f"Halted cleanly (budget cap reached: tokens={total_tokens}, cost=${total_cost:.4f}).",
                stop_reason="budget_cap",
                steps=step,
                total_tokens=total_tokens,
                total_cost_usd=total_cost,
                elapsed_seconds=round(elapsed, 4),
                trace=trace,
            )
        if elapsed >= timeout_seconds:
            return AgentRunResult(
                answer=f"Halted cleanly (timeout={timeout_seconds}s exceeded).",
                stop_reason="timeout",
                steps=step,
                total_tokens=total_tokens,
                total_cost_usd=total_cost,
                elapsed_seconds=round(elapsed, 4),
                trace=trace,
            )

        step += 1
        if runtime is not None and offline_planner is None:
            messages = runtime.prepare(messages, step)
            active_schemas = runtime.tool_schemas
        checkpoint()
        if offline_planner is not None:
            decision = offline_planner.next_step(messages)
            step_tokens = count_messages_tokens(messages, client.config.model) + 25
            total_tokens += step_tokens
            total_cost = round(total_cost + (step_tokens / 1_000_000.0) * 0.25, 8)
            tool_calls = decision.get("tool_calls") or []
            final_text = decision.get("content")
        else:
            res = client.complete(messages, tools=active_schemas, temperature=0.0,
                                  timeout=max(0.1, timeout_seconds - elapsed))
            total_tokens += res.usage.input_tokens + res.usage.output_tokens
            total_cost = round(total_cost + res.usage.estimated_cost_usd, 8)
            raw_msg = res.raw.choices[0].message
            raw_tcs = getattr(raw_msg, "tool_calls", None) or []
            tool_calls = [
                {
                    "id": tc.id,
                    "name": tc.function.name,
                    "arguments": tc.function.arguments or "{}",
                }
                for tc in raw_tcs
            ]
            final_text = res.text if not tool_calls else None

        if not tool_calls:
            if runtime is not None:
                valid, reason = runtime.verify(str(final_text or ""))
                if not valid:
                    final_text = "Verification failed: " + reason
                runtime.finish(str(final_text or ""), "completed" if valid else "verification_failed")
            st = AgentStep(
                step=step,
                action="final_answer",
                summary=str(final_text or "")[:160],
                tokens_so_far=total_tokens,
                cost_usd_so_far=total_cost,
            )
            trace.append(st)
            if on_trace:
                on_trace(st)
            return AgentRunResult(
                answer=str(final_text or ""),
                stop_reason="completed" if runtime is None or valid else "verification_failed",
                steps=step,
                total_tokens=total_tokens,
                total_cost_usd=total_cost,
                elapsed_seconds=round(time.monotonic() - start, 4),
                trace=trace,
            )

        messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {"name": tc["name"], "arguments": tc["arguments"] if isinstance(tc["arguments"], str) else json.dumps(tc["arguments"], sort_keys=True)},
                    }
                    for tc in tool_calls
                ],
            }
        )
        checkpoint()

        for tc in tool_calls:
            sig = f"{tc['name']}:{json.dumps(tc['arguments'], sort_keys=True)}"
            seen_calls[sig] = seen_calls.get(sig, 0) + 1
            if seen_calls[sig] > max_duplicate_calls:
                st = AgentStep(
                    step=step,
                    action="duplicate_loop_halt",
                    tool_name=tc["name"],
                    arguments=tc["arguments"],
                    ok=False,
                    summary=f"Duplicate tool call detected ({seen_calls[sig]}x): {sig}",
                    tokens_so_far=total_tokens,
                    cost_usd_so_far=total_cost,
                )
                trace.append(st)
                if on_trace:
                    on_trace(st)
                return AgentRunResult(
                    answer=f"Halted cleanly due to duplicate-call loop on {tc['name']}. Partial trace preserved ({len(trace)} entries).",
                    stop_reason="duplicate_loop",
                    steps=step,
                    total_tokens=total_tokens,
                    total_cost_usd=total_cost,
                    elapsed_seconds=round(time.monotonic() - start, 4),
                    trace=trace,
                )

            tr = dispatcher.execute(tc["name"], tc["arguments"])
            st = AgentStep(
                step=step,
                action="tool_call",
                tool_name=tc["name"],
                arguments=tc["arguments"],
                ok=tr.ok,
                summary=(tr.error or json.dumps(tr.data))[:160],
                tokens_so_far=total_tokens,
                cost_usd_so_far=total_cost,
            )
            trace.append(st)
            if on_trace:
                on_trace(st)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": tr.model_dump_json(),
                }
            )
            checkpoint()
