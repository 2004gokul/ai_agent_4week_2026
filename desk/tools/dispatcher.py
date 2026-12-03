"""Challenge 06: JSON-Schema tool definitions and single-round parallel tool dispatcher."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from pydantic import BaseModel, Field, ValidationError

from desk.llm import LLMClient
from desk.schemas import ToolResult
from desk.tools.business import BusinessToolbox
from desk.tools.outbox import draft_email
from desk.tools.outreach import verify_outreach
from desk.evals.tracing import trace_operation


class GetOrderArgs(BaseModel):
    order_id: str = Field(..., min_length=3)


class SearchCatalogArgs(BaseModel):
    query: str = Field(..., min_length=1)
    filters: dict[str, Any] | None = None


class CheckStockArgs(BaseModel):
    sku: str = Field(..., min_length=3)


class CalculateArgs(BaseModel):
    expression: str = Field(..., min_length=1)


class SearchPoliciesArgs(BaseModel):
    query: str = Field(..., min_length=1)


class ListOrdersArgs(BaseModel):
    customer: str | None = None
    status: str | None = None
    min_days_delayed: int | None = None


class DraftEmailArgs(BaseModel):
    to: str = Field(..., min_length=3)
    subject: str = Field(..., min_length=2)
    body: str = Field(..., min_length=5)


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_order",
            "description": "Fetch live order status, items, carrier, and dates from orders.db.",
            "parameters": GetOrderArgs.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_catalog",
            "description": "Search industrial product catalog with optional filters (category, max_price, in_stock_only).",
            "parameters": SearchCatalogArgs.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_stock",
            "description": "Check live inventory quantity and unit price for an exact SKU.",
            "parameters": CheckStockArgs.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": "Evaluate arithmetic expressions deterministically (discounts, totals, percentages).",
            "parameters": CalculateArgs.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_policies",
            "description": "Search Meridian Supply Co. policy markdown docs with effective-date preference.",
            "parameters": SearchPoliciesArgs.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_orders",
            "description": "Filter orders by customer, status, and minimum days delayed.",
            "parameters": ListOrdersArgs.model_json_schema(),
        },
    },
    {
        "type": "function",
        "function": {
            "name": "draft_email",
            "description": "Write an email draft JSON file to outbox/.",
            "parameters": DraftEmailArgs.model_json_schema(),
        },
    },
]


@dataclass
class ToolCallLog:
    tool_name: str
    arguments: dict[str, Any]
    result: ToolResult


class ToolDispatcher:
    """Validates tool arguments, runs parallel tool calls, and returns structured error dicts."""

    def __init__(self, toolbox: BusinessToolbox | None = None) -> None:
        self.toolbox = toolbox or BusinessToolbox()
        self.logs: list[ToolCallLog] = []
        self.tool_schemas: list[dict[str, Any]] = list(TOOL_SCHEMAS)
        self._validators: dict[str, type[BaseModel]] = {
            "get_order": GetOrderArgs,
            "search_catalog": SearchCatalogArgs,
            "check_stock": CheckStockArgs,
            "calculate": CalculateArgs,
            "search_policies": SearchPoliciesArgs,
            "list_orders": ListOrdersArgs,
            "draft_email": DraftEmailArgs,
        }
        self._handlers: dict[str, Callable[..., Any]] = {
            "get_order": lambda a: self.toolbox.get_order(a.order_id),
            "search_catalog": lambda a: self.toolbox.search_catalog(a.query, a.filters),
            "check_stock": lambda a: self.toolbox.check_stock(a.sku),
            "calculate": lambda a: self.toolbox.calculate(a.expression),
            "search_policies": lambda a: self.toolbox.search_policies(a.query),
            "list_orders": lambda a: self.toolbox.list_orders(
                customer=a.customer, status=a.status, min_days_delayed=a.min_days_delayed
            ),
            "draft_email": lambda a: draft_email(
                a.to, a.subject, a.body, outbox_dir=self.toolbox.config.outbox_dir
            ),
        }

    @trace_operation("gen_ai.execute_tool")
    def execute(self, tool_name: str, raw_args: str | dict[str, Any]) -> ToolResult:
        try:
            args_dict = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except Exception as exc:  # noqa: BLE001
            res = ToolResult(ok=False, tool_name=tool_name, error=f"Invalid JSON arguments: {exc}")
            self.logs.append(ToolCallLog(tool_name, {"raw": raw_args}, res))
            return res

        validator = self._validators.get(tool_name)
        handler = self._handlers.get(tool_name)
        if validator is None or handler is None:
            res = ToolResult(ok=False, tool_name=tool_name, error=f"Unknown tool: {tool_name}")
            self.logs.append(ToolCallLog(tool_name, args_dict, res))
            return res

        try:
            validated = validator.model_validate(args_dict)
            if tool_name == "draft_email":
                verify_outreach(self.toolbox, validated.to, validated.subject, validated.body)
            data = handler(validated)
            res = ToolResult(ok=True, tool_name=tool_name, data=data)
        except (ValidationError, KeyError, ValueError, Exception) as exc:  # noqa: BLE001
            res = ToolResult(ok=False, tool_name=tool_name, error=f"{type(exc).__name__}: {exc}")

        self.logs.append(ToolCallLog(tool_name, args_dict, res))
        return res


def run_single_round_tools(
    query: str,
    client: LLMClient,
    dispatcher: ToolDispatcher,
) -> dict[str, Any]:
    """Ch06 single-round tool calling: 1 model tool-plan turn -> execute batch -> 1 synthesis turn."""
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "You are Desk. Use tools when live order, catalog, stock, math, or policy facts are needed. "
                "If a tool returns an error, explain it gracefully."
            ),
        },
        {"role": "user", "content": query},
    ]

    if client._client is None:
        # Offline deterministic planner supporting parallel single-round tool dispatch
        low = query.lower()
        planned: list[tuple[str, dict[str, Any]]] = []
        import re
        for oid in re.findall(r"MS-\d{5}", query.upper()):
            planned.append(("get_order", {"order_id": oid}))
        for sku in re.findall(r"MS-[A-Z]{3}-\d{4}", query.upper()):
            planned.append(("check_stock", {"sku": sku}))
        if "12%" in low and "340" in low and "1875" in low.replace(",", ""):
            planned.append(("search_policies", {"query": "Tier 2 bulk discount 340 units"}))
            planned.append(("calculate", {"expression": "340 * 1875 * (1 - 0.12)"}))
        elif "apex industries" in low and "delayed" in low:
            # Single-round limitation: cannot enumerate all Apex orders, check stock per SKU, search policy, and write outbox in 1 round!
            planned.append(("search_policies", {"query": "Delay SLA Clause 4.2 delayed more than 5 days"}))
        elif not planned:
            if "valve" in low or "catalog" in low:
                planned.append(("search_catalog", {"query": "brass valve"}))
            else:
                planned.append(("search_policies", {"query": query}))

        results = [dispatcher.execute(name, args) for name, args in planned]
        if "apex industries" in low and "delayed" in low:
            answer = (
                "Incomplete (single-round bottleneck): Retrieved Delay SLA policy, but single-round dispatch "
                "cannot dynamically chain `list_orders` -> `check_stock` per SKU -> `draft_email` across turns."
            )
        else:
            parts = []
            for r in results:
                if r.ok:
                    parts.append(f"[{r.tool_name}] {json.dumps(r.data)}")
                else:
                    parts.append(f"[{r.tool_name} error] {r.error}")
            answer = "\n".join(parts)
        return {"answer": answer, "tool_calls": [r.model_dump() for r in results]}

    first = client.complete(messages, tools=TOOL_SCHEMAS, temperature=0.0)
    raw_msg = first.raw.choices[0].message
    tool_calls = getattr(raw_msg, "tool_calls", None) or []
    if not tool_calls:
        return {"answer": first.text, "tool_calls": []}

    messages.append(
        {
            "role": "assistant",
            "content": raw_msg.content or "",
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in tool_calls
            ],
        }
    )
    executed: list[dict[str, Any]] = []
    for tc in tool_calls:
        res = dispatcher.execute(tc.function.name, tc.function.arguments)
        executed.append(res.model_dump())
        messages.append(
            {
                "role": "tool",
                "tool_call_id": tc.id,
                "content": res.model_dump_json(),
            }
        )

    final = client.complete(messages, temperature=0.0)
    return {"answer": final.text, "tool_calls": executed}
