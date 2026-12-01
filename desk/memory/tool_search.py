"""Tools-on-demand registry replacing 50+ upfront schemas with a `tool_search` meta-tool."""

from __future__ import annotations

import re
from typing import Any


TOOL_SEARCH_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "tool_search",
        "description": "Search available tools by keyword/capability and load their schemas on demand.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Capability keywords (e.g., 'order status', 'stock', 'email')"},
                "top_k": {"type": "integer", "default": 4},
            },
            "required": ["query"],
        },
    },
}


class OnDemandToolCatalog:
    """Holds all MCP/local tool schemas offline and loads only matched tools on demand."""

    def __init__(self, all_schemas: list[dict[str, Any]]) -> None:
        self.all_schemas = {s["function"]["name"]: s for s in all_schemas}
        self.active_names: set[str] = set()

    def search(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        q_tokens = set(re.findall(r"[a-z0-9_]+", query.lower()))
        scored: list[tuple[int, str, dict[str, Any]]] = []
        for name, schema in self.all_schemas.items():
            desc = schema["function"].get("description", "")
            hay = set(re.findall(r"[a-z0-9_]+", f"{name} {desc}".lower()))
            overlap = len(q_tokens & hay)
            if overlap > 0 or query.lower() in name.lower():
                scored.append((overlap + (2 if query.lower() in name.lower() else 0), name, schema))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        matched = [s for _, _, s in scored[:top_k]]
        for s in matched:
            self.active_names.add(s["function"]["name"])
        return matched

    def current_prompt_schemas(self) -> list[dict[str, Any]]:
        schemas = [TOOL_SEARCH_SCHEMA]
        for name in sorted(self.active_names):
            schemas.append(self.all_schemas[name])
        return schemas
