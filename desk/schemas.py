"""Core Pydantic schemas used across extraction, tools, and orchestration."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field

IntentType = Literal["order", "status", "complaint", "return", "other"]
UrgencyType = Literal["low", "normal", "high", "critical"]


class LineItemRequest(BaseModel):
    sku_or_desc: str = Field(..., min_length=1)
    qty: int = Field(..., gt=0)
    unit: str = Field(default="pcs", min_length=1)


class OrderRequest(BaseModel):
    customer: str = Field(..., min_length=1)
    intent: IntentType
    secondary_intents: list[IntentType] = Field(default_factory=list)
    line_items: list[LineItemRequest] = Field(default_factory=list)
    requested_date: str | None = None
    urgency: UrgencyType = "normal"
    confidence: float = Field(..., ge=0.0, le=1.0)
    order_ids: list[str] = Field(default_factory=list)


class ToolResult(BaseModel):
    ok: bool
    tool_name: str
    data: Any = None
    error: str | None = None


class SubagentReport(BaseModel):
    agent_name: str
    batch_id: str
    status: Literal["ok", "partial", "failed"] = "ok"
    findings: list[dict[str, Any]] = Field(default_factory=list)
    tokens_used: int = 0
    cost_usd: float = 0.0
    notes: str = ""
