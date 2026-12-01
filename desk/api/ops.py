"""Ops release control: versioned prompt registry, canary rollout/rollback, and latency SLOs."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

from desk.llm import DEFAULT_SYSTEM_PROMPT


@dataclass
class PromptReleaseState:
    active_version: str = "v1.0"
    previous_version: str = "v1.0"
    canary_version: str | None = None
    canary_percent: int = 0
    prompts: dict[str, str] = field(
        default_factory=lambda: {
            "v1.0": DEFAULT_SYSTEM_PROMPT,
        }
    )


class OpsController:
    def __init__(self) -> None:
        self.state = PromptReleaseState()
        self._latencies_ms: list[float] = []
        self._errors: int = 0
        self._requests: int = 0
        self._lock = threading.Lock()

    def rollout_prompt(self, version: str, prompt_text: str, canary_percent: int = 10) -> dict[str, Any]:
        self.state.prompts[version] = prompt_text
        if canary_percent >= 100:
            self.state.previous_version = self.state.active_version
            self.state.active_version = version
            self.state.canary_version = None
            self.state.canary_percent = 0
        else:
            self.state.canary_version = version
            self.state.canary_percent = canary_percent
        return self.release_status()

    def promote_canary(self) -> dict[str, Any]:
        if not self.state.canary_version:
            raise ValueError("No canary version active.")
        self.state.previous_version = self.state.active_version
        self.state.active_version = self.state.canary_version
        self.state.canary_version = None
        self.state.canary_percent = 0
        return self.release_status()

    def rollback(self) -> dict[str, Any]:
        """1-step instant rollback to previous_version and clear any canary."""
        self.state.canary_version = None
        self.state.canary_percent = 0
        self.state.active_version = self.state.previous_version
        return self.release_status()

    def get_prompt_for_request(self, request_index: int = 0) -> tuple[str, str]:
        if self.state.canary_version and (request_index % 100) < self.state.canary_percent:
            v = self.state.canary_version
            return v, self.state.prompts[v]
        v = self.state.active_version
        return v, self.state.prompts[v]

    def release_status(self) -> dict[str, Any]:
        return {
            "active_version": self.state.active_version,
            "previous_version": self.state.previous_version,
            "canary_version": self.state.canary_version,
            "canary_percent": self.state.canary_percent,
        }

    def record_request(self, latency_ms: float, *, ok: bool = True) -> None:
        with self._lock:
            self._requests += 1
            self._latencies_ms.append(latency_ms)
            if not ok:
                self._errors += 1

    def metrics_summary(self) -> dict[str, Any]:
        with self._lock:
            lats = sorted(self._latencies_ms)
            n = len(lats)
            p50 = lats[int(0.50 * (n - 1))] if n else 0.0
            p95 = lats[int(0.95 * (n - 1))] if n else 0.0
            return {
                "requests": self._requests,
                "errors": self._errors,
                "error_rate": round(self._errors / self._requests, 4) if self._requests else 0.0,
                "p50_latency_ms": round(p50, 3),
                "p95_latency_ms": round(p95, 3),
            }
