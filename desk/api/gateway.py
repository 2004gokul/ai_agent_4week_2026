"""AI Gateway with multi-provider failover, per-tenant budgets, rate limiting, and tiered routing."""

from __future__ import annotations

import threading
import time
import os
import queue
import json
import hashlib
from dataclasses import dataclass, replace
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
            fallback_cfg = replace(self.config, base_url=os.getenv("DESK_FALLBACK_BASE_URL", self.config.base_url),
                                   api_key=os.getenv("DESK_FALLBACK_API_KEY", self.config.api_key))
            self.providers = [
                ProviderRoute("primary", LLMClient(config=self.config)),
                ProviderRoute("fallback", LLMClient(config=fallback_cfg)),
            ]
        self.per_tenant_budget_usd = per_tenant_budget_usd
        self.per_tenant_rpm = per_tenant_rpm
        self._rate_lock = threading.Lock()
        self._req_timestamps: dict[str, list[float]] = {}
        self.failover_events: list[dict[str, Any]] = []
        # Warm tokenizers once, before accepting concurrent requests.
        from desk.llm import count_tokens
        count_tokens("warmup", self.config.model)
        self.redis = None
        if os.getenv("REDIS_URL"):
            import redis
            self.redis = redis.Redis.from_url(os.environ["REDIS_URL"], decode_responses=True)
        self._cache = {}

    def select_model(self, task_tier: str) -> str:
        """Tiered model routing: cheap/fast for extraction, strong for planning."""
        if task_tier in {"extraction", "classification"}:
            return os.getenv("DESK_SMALL_MODEL", "gpt-4o-mini")
        if task_tier in {"planning", "audit", "orchestration"}:
            return os.getenv("DESK_PLANNER_MODEL", "gpt-4o")
        return self.config.model or "gpt-4o-mini"

    def _check_limits(self, tenant_id: str, user_id: str = "") -> None:
        spend = self.tenant_manager.get_spend_report(tenant_id)["total_cost_usd"]
        if spend >= self.per_tenant_budget_usd:
            raise GatewayBudgetError(f"Tenant '{tenant_id}' exceeded budget (${spend:.4f} >= ${self.per_tenant_budget_usd:.4f}).")
        user_spend = next((u["cost_usd"] for u in self.tenant_manager.get_spend_report(tenant_id)["by_user"] if u["user_id"] == user_id), 0)
        if user_spend >= float(os.getenv("DESK_USER_BUDGET_USD", str(self.per_tenant_budget_usd))):
            raise GatewayBudgetError("User spend limit exceeded.")

        now = time.monotonic()
        if self.redis:
            minute = int(time.time() // 60)
            for kind, identity in (("tenant", tenant_id), ("user", tenant_id + ":" + user_id)):
                key = f"desk:rpm:{kind}:{identity}:{minute}"
                count = self.redis.incr(key)
                self.redis.expire(key, 120)
                if count > self.per_tenant_rpm:
                    raise GatewayBudgetError("Request rate limit exceeded.")
            return
        with self._rate_lock:
            hist = [t for t in self._req_timestamps.get(tenant_id, []) if now - t < 60.0]
            if len(hist) >= self.per_tenant_rpm:
                raise GatewayBudgetError(f"Tenant '{tenant_id}' exceeded {self.per_tenant_rpm} RPM rate limit.")
            hist.append(now)
            self._req_timestamps[tenant_id] = hist

    def _cache_key(self, tenant_id, user_id, messages, model):
        return "desk:completion:" + hashlib.sha256(json.dumps([tenant_id, user_id, model, messages], sort_keys=True).encode()).hexdigest()

    def _cached(self, key):
        if self.redis:
            raw = self.redis.get(key)
            return json.loads(raw) if raw else None
        item = self._cache.get(key)
        return item[1] if item and item[0] > time.monotonic() else None

    def _store_cache(self, key, value):
        ttl = int(os.getenv("DESK_COMPLETION_CACHE_TTL", "60"))
        if ttl <= 0:
            return
        if self.redis:
            self.redis.setex(key, ttl, json.dumps(value))
        else:
            if len(self._cache) >= 256:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = (time.monotonic() + ttl, value)

    def complete(
        self,
        tenant_id: str,
        messages: list[dict[str, Any]],
        *,
        task_tier: str = "chat",
        user_id: str = "",
    ) -> dict[str, Any]:
        self._check_limits(tenant_id, user_id)
        model = self.select_model(task_tier)
        cache_key = self._cache_key(tenant_id, user_id, messages, model)
        cached = self._cached(cache_key)
        if cached:
            return {**cached, "cost_usd": 0.0, "cache_hit": True}
        errors: list[str] = []

        for idx, route in enumerate(self.providers):
            if not route.healthy:
                errors.append(f"{route.name}: marked unhealthy")
                continue
            try:
                res: CompletionResult = route.client.complete(messages, model=model)
                total_tokens = res.usage.input_tokens + res.usage.output_tokens
                self.tenant_manager.record_usage(tenant_id, model, total_tokens, res.usage.estimated_cost_usd, user_id)
                result = {
                    "text": res.text,
                    "provider": route.name,
                    "model": model,
                    "tokens": total_tokens,
                    "cost_usd": res.usage.estimated_cost_usd,
                    "latency_ms": res.usage.latency_ms,
                    "failover_used": idx > 0,
                }
                self._store_cache(cache_key, result)
                return result
            except Exception as exc:  # noqa: BLE001
                route.healthy = False
                errors.append(f"{route.name}: {exc}")
                self.failover_events.append(
                    {"tenant_id": tenant_id, "failed_provider": route.name, "error": str(exc)}
                )

        raise LLMError(f"All AI Gateway providers failed: {errors}")

    def stream(self, tenant_id, messages, *, task_tier="chat", user_id=""):
        """Yield provider deltas as they arrive; fail over only before exposing output.

        A failure after output begins returns an explicit error event instead of
        replaying tokens from another provider and silently corrupting the answer.
        """
        self._check_limits(tenant_id, user_id)
        model = self.select_model(task_tier)
        cache_key = self._cache_key(tenant_id, user_id, messages, model)
        cached = self._cached(cache_key)
        if cached:
            yield {"token": cached["text"]}
            yield {"done": True, **{k: cached[k] for k in ("provider", "model", "failover_used")}, "cost_usd": 0.0, "cache_hit": True}
            return
        for index, route in enumerate(self.providers):
            if not route.healthy:
                continue
            events = queue.Queue(maxsize=256)
            cancelled = threading.Event()

            def put(item):
                while not cancelled.is_set():
                    try:
                        events.put(item, timeout=0.2)
                        return
                    except queue.Full:
                        continue
                raise RuntimeError("Stream disconnected")

            def produce():
                try:
                    result = route.client.stream_complete(messages, model=model, on_token=lambda token: put(("token", token)))
                    put(("done", result))
                except Exception as exc:
                    if not cancelled.is_set():
                        put(("error", exc))

            producer = threading.Thread(target=produce, daemon=True)
            producer.start()
            emitted = False
            collected = []
            try:
                while True:
                    kind, value = events.get(timeout=120)
                    if kind == "token":
                        emitted = True
                        collected.append(value)
                        yield {"token": value}
                    elif kind == "done":
                        usage = value.usage
                        self.tenant_manager.record_usage(tenant_id, model, usage.input_tokens + usage.output_tokens, usage.estimated_cost_usd, user_id)
                        self._store_cache(cache_key, {"text": "".join(collected), "provider": route.name, "model": model, "failover_used": index > 0})
                        yield {"done": True, "provider": route.name, "model": model, "cost_usd": usage.estimated_cost_usd, "failover_used": index > 0}
                        return
                    else:
                        self.failover_events.append({"tenant_id": tenant_id, "failed_provider": route.name, "error": type(value).__name__})
                        if emitted:
                            yield {"error": "Provider stream interrupted; please retry.", "done": False}
                            return
                        break
            finally:
                cancelled.set()
        raise LLMError("All AI Gateway providers failed before producing output.")
