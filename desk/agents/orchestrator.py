"""Lead Orchestrator partitioning 500 orders across parallel workers + verifier + blackboard."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any

from desk.agents.blackboard import Blackboard
from desk.agents.verifier import VerifierAgent
from desk.agents.workers import PolicyAuditor, PricingAuditor, Summariser
from desk.config import DeskConfig
from desk.schemas import SubagentReport
from desk.tools.business import BusinessToolbox


class LeadOrchestrator:
    def __init__(
        self,
        *,
        config: DeskConfig | None = None,
        blackboard_dir: Path | None = None,
        batch_size: int = 50,
        max_workers: int = 5,
        per_worker_timeout_s: float = 10.0,
        max_retries: int = 2,
        price_tolerance: float = 1e-4,
        simulated_worker_io_ms: float = 0.0,
    ) -> None:
        self.config = config or DeskConfig.from_env()
        self.blackboard = Blackboard(blackboard_dir or (self.config.data_dir.parent / "tmp" / "blackboard"))
        self.batch_size = batch_size
        self.max_workers = max_workers
        self.per_worker_timeout_s = per_worker_timeout_s
        self.max_retries = max_retries
        self.price_tolerance = price_tolerance
        self.simulated_worker_io_ms = simulated_worker_io_ms
        self.toolbox = BusinessToolbox(config=self.config)

    def _run_with_retry(self, fn, *args) -> SubagentReport:
        last_exc: Exception | None = None
        for _ in range(self.max_retries + 1):
            try:
                return fn(*args)
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
        raise RuntimeError(f"Worker failed after retries: {last_exc}")

    def run_full_audit(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        orders = self.toolbox.list_orders()
        batches = [
            (f"batch_{i // self.batch_size + 1:02d}", orders[i : i + self.batch_size])
            for i in range(0, len(orders), self.batch_size)
        ]

        pricing_auditor = PricingAuditor(
            self.config.catalog_path,
            price_tolerance=self.price_tolerance,
            simulated_io_ms=self.simulated_worker_io_ms,
        )
        policy_auditor = PolicyAuditor(simulated_io_ms=self.simulated_worker_io_ms)

        pricing_reports: list[SubagentReport] = []
        policy_reports: list[SubagentReport] = []

        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            p_futs = {pool.submit(self._run_with_retry, pricing_auditor.run, bid, b): bid for bid, b in batches}
            pol_futs = {pool.submit(self._run_with_retry, policy_auditor.run, bid, b): bid for bid, b in batches}

            for fut in p_futs:
                pricing_reports.append(fut.result(timeout=self.per_worker_timeout_s))
            for fut in pol_futs:
                policy_reports.append(fut.result(timeout=self.per_worker_timeout_s))

        raw_pricing = [f for rep in pricing_reports for f in rep.findings]
        raw_policy = [f for rep in policy_reports for f in rep.findings]

        self.blackboard.write_artifact("pricing_raw", raw_pricing)
        self.blackboard.write_artifact("policy_raw", raw_policy)

        verifier = VerifierAgent(self.config.db_path, self.config.catalog_path)
        verifier_report = verifier.verify(raw_pricing)

        summariser = Summariser()
        summary_report = summariser.run(verifier_report.findings, raw_policy)
        self.blackboard.write_artifact("customer_summary", summary_report.findings)

        orchestrator_tokens = 320 + len(batches) * 45
        pricing_tokens = sum(r.tokens_used for r in pricing_reports)
        policy_tokens = sum(r.tokens_used for r in policy_reports)
        verifier_tokens = verifier_report.tokens_used
        summariser_tokens = summary_report.tokens_used
        total_tokens = orchestrator_tokens + pricing_tokens + policy_tokens + verifier_tokens + summariser_tokens
        total_cost = round((total_tokens / 1_000_000.0) * 0.15, 8)
        elapsed = round(time.perf_counter() - t0, 4)

        return {
            "orders_audited": len(orders),
            "batches": len(batches),
            "pricing_mismatches_count": len(verifier_report.findings),
            "pricing_mismatches": verifier_report.findings,
            "policy_violations_count": len(raw_policy),
            "customers_impacted": len(summary_report.findings),
            "elapsed_seconds": elapsed,
            "token_breakdown": {
                "orchestrator": orchestrator_tokens,
                "pricing_workers": pricing_tokens,
                "policy_workers": policy_tokens,
                "verifier": verifier_tokens,
                "summariser": summariser_tokens,
                "total": total_tokens,
            },
            "total_cost_usd": total_cost,
        }
