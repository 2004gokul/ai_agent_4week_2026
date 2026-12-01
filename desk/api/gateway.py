"""AI Gateway with multi-provider failover, per-tenant budgets, rate limiting, and tiered routing."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

from desk.api.tenants import TenantManager
from desk.config import DeskConfig
from desk.llm import CompletionResult, LLMClient, LLMError


class GatewayBudgetError(RuntimeError):
    """Raised when a tenant exceeds its USD budget or RPM rate limit."""


@dataclass
class ProviderRoute:
    name: str
    client: LLMClient
    healthy: bool = True


class AIGateway:
    """Routes requests across primary/fallback providers with tiered model selection."""

    def __init__(
        self,
        *,
        tenant_manager: TenantManager,
        config: DeskConfig | None = None,
        providers: list[ProviderRoute] | None = None,
        per_tenant_budget_usd: float = 5.0,
        per_tenant_rpm: int = 1000,
    ) -> None:
        self.tenant_manager = tenant_manager
        self.config = config or DeskConfig.from_env()
        if providers is not None:
            self.providers = providers
        else:
            self.providers = [
                ProviderRoute("primary", LLMClient(config=self.config)),
                ProviderRoute("fallback", LLMClient(config=self.config)),
            ]
        self.per_tenant_budget_usd = per_tenant_budget_usd
        self.per_tenant_rpm = per_tenant_rpm
        self._rate_lock = threading.Lock()
        self._req_timestamps: dict[str, list[float]] = {}
        self.failover_events: list[dict[str, Any]] = []

    def select_model(self, task_tier: str) -> str:
        """Tiered model routing: cheap/fast for extraction, strong for planning."""
        if task_tier in {"extraction", "classification"}:
            return "gpt-4o-mini"
        if task_tier in {"planning", "audit", "orchestration"}:
            return "gpt-4o"
        return self.config.model or "gpt-4o-mini"

    def _check_limits(self, tenant_id: str) -> None:
        spend = self.tenant_manager.get_spend_report(tenant_id)["total_cost_usd"]
        if spend >= self.per_tenant_budget_usd:
            raise GatewayBudgetError(f"Tenant '{tenant_id}' exceeded budget (${spend:.4f} >= ${self.per_tenant_budget_usd:.4f}).")

        now = time.monotonic()
        with self._rate_lock:
            hist = [t for t in self._req_timestamps.get(tenant_id, []) if now - t < 60.0]
            if len(hist) >= self.per_tenant_rpm:
                raise GatewayBudgetError(f"Tenant '{tenant_id}' exceeded {self.per_tenant_rpm} RPM rate limit.")
            hist.append(now)
            self._req_timestamps[tenant_id] = hist

    def complete(
        self,
        tenant_id: str,
        messages: list[dict[str, Any]],
        *,
        task_tier: str = "chat",
    ) -> dict[str, Any]:
        self._check_limits(tenant_id)
        model = self.select_model(task_tier)
        errors: list[str] = []

        for idx, route in enumerate(self.providers):
            if not route.healthy:
                errors.append(f"{route.name}: marked unhealthy")
                continue
            try:
                res: CompletionResult = route.client.complete(messages, model=model)
                total_tokens = res.usage.input_tokens + res.usage.output_tokens
                self.tenant_manager.record_usage(tenant_id, model, total_tokens, res.usage.estimated_cost_usd)
                return {
                    "text": res.text,
                    "provider": route.name,
                    "model": model,
                    "tokens": total_tokens,
                    "cost_usd": res.usage.estimated_cost_usd,
                    "latency_ms": res.usage.latency_ms,
                    "failover_used": idx > 0,
                }
            except Exception as exc:  # noqa: BLE001
                route.healthy = False
                errors.append(f"{route.name}: {exc}")
                self.failover_events.append(
                    {"tenant_id": tenant_id, "failed_provider": route.name, "error": str(exc)}
                )

        raise LLMError(f"All AI Gateway providers failed: {errors}")
