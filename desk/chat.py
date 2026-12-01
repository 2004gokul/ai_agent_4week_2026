"""Stateful multi-turn chat session with sliding window truncation and JSON persistence."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from desk.config import DeskConfig
from desk.llm import DEFAULT_SYSTEM_PROMPT, LLMClient, count_messages_tokens, count_tokens


@dataclass
class ChatSession:
    client: LLMClient
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    max_window_tokens: int = 3000
    max_window_turns: int = 20
    sessions_dir: Path = field(default_factory=lambda: DeskConfig.from_env().sessions_dir)
    messages: list[dict[str, str]] = field(default_factory=list)
    cumulative_input_tokens: int = 0
    cumulative_output_tokens: int = 0
    cumulative_cost_usd: float = 0.0
    truncated_messages_count: int = 0

    def __post_init__(self) -> None:
        if not self.messages:
            self.messages = [{"role": "system", "content": self.system_prompt}]

    def reset(self) -> None:
        self.messages = [{"role": "system", "content": self.system_prompt}]
        self.cumulative_input_tokens = 0
        self.cumulative_output_tokens = 0
        self.cumulative_cost_usd = 0.0
        self.truncated_messages_count = 0

    def _windowed_messages(self) -> list[dict[str, str]]:
        """Keep system prompt + newest turns that fit within turn & token caps."""
        system = self.messages[:1]
        history = self.messages[1:]
        max_msgs = self.max_window_turns * 2
        if len(history) > max_msgs:
            dropped = len(history) - max_msgs
            self.truncated_messages_count += dropped
            history = history[-max_msgs:]

        model = self.client.config.model
        while len(history) > 2 and count_messages_tokens(system + history, model) > self.max_window_tokens:
            history = history[2:]
            self.truncated_messages_count += 2
        return system + history

    def send(self, user_text: str, on_token: Callable[[str], None] | None = None) -> tuple[str, dict[str, Any]]:
        self.messages.append({"role": "user", "content": user_text})
        window = self._windowed_messages()
        result = self.client.stream_complete(window, on_token=on_token)
        self.messages.append({"role": "assistant", "content": result.text})

        self.cumulative_input_tokens += result.usage.input_tokens
        self.cumulative_output_tokens += result.usage.output_tokens
        self.cumulative_cost_usd = round(self.cumulative_cost_usd + result.usage.estimated_cost_usd, 8)

        stats = {
            "turn_in": result.usage.input_tokens,
            "turn_out": result.usage.output_tokens,
            "cum_in": self.cumulative_input_tokens,
            "cum_out": self.cumulative_output_tokens,
            "cum_cost_usd": self.cumulative_cost_usd,
            "latency_ms": result.usage.latency_ms,
            "window_messages": len(window),
            "history_messages": len(self.messages) - 1,
        }
        return result.text, stats

    def save(self, name: str) -> Path:
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch for ch in name if ch.isalnum() or ch in {"-", "_"}) or "session"
        path = self.sessions_dir / f"{safe}.json"
        payload = {
            "system_prompt": self.system_prompt,
            "messages": self.messages,
            "cumulative_input_tokens": self.cumulative_input_tokens,
            "cumulative_output_tokens": self.cumulative_output_tokens,
            "cumulative_cost_usd": self.cumulative_cost_usd,
        }
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return path

    def load(self, name: str) -> Path:
        safe = "".join(ch for ch in name if ch.isalnum() or ch in {"-", "_"}) or "session"
        path = self.sessions_dir / f"{safe}.json"
        if not path.exists():
            raise FileNotFoundError(f"Session file not found: {path}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.system_prompt = payload["system_prompt"]
        self.messages = payload["messages"]
        self.cumulative_input_tokens = int(payload.get("cumulative_input_tokens", 0))
        self.cumulative_output_tokens = int(payload.get("cumulative_output_tokens", 0))
        self.cumulative_cost_usd = float(payload.get("cumulative_cost_usd", 0.0))
        return path

    def handle_command(self, line: str) -> str | None:
        stripped = line.strip()
        if stripped == "/reset":
            self.reset()
            return "Session reset."
        if stripped.startswith("/save "):
            name = stripped.split(maxsplit=1)[1]
            p = self.save(name)
            return f"Saved session to {p}"
        if stripped.startswith("/load "):
            name = stripped.split(maxsplit=1)[1]
            p = self.load(name)
            return f"Loaded session from {p} ({len(self.messages) - 1} history messages)"
        return None
