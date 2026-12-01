"""Stage 4 (Ch09): Context budget metering, output offloading, compaction, tool search, and memory."""

from desk.memory.budget import BudgetMeter, StepBudgetBreakdown
from desk.memory.compaction import CompactionState, compact_messages
from desk.memory.hygiene import sanitize_tool_output
from desk.memory.store import CustomerMemoryStore, Scratchpad
from desk.memory.tool_search import TOOL_SEARCH_SCHEMA, OnDemandToolCatalog

__all__ = [
    "BudgetMeter",
    "CompactionState",
    "CustomerMemoryStore",
    "OnDemandToolCatalog",
    "Scratchpad",
    "StepBudgetBreakdown",
    "TOOL_SEARCH_SCHEMA",
    "compact_messages",
    "sanitize_tool_output",
]
