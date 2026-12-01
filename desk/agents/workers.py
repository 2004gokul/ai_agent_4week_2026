"""Isolated subagent workers: PricingAuditor, PolicyAuditor, and Summariser."""

from __future__ import annotations

import csv
import datetime as dt
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from desk.config import DeskConfig
from desk.llm import count_tokens
from desk.schemas import SubagentReport


class PricingAuditor:
    """Scoped subagent with fresh context auditing a batch of orders against catalog.csv."""

    name = "PricingAuditor"

    def __init__(
        self,
        catalog_path: Path,
        *,
        token_budget: int = 12_000,
        price_tolerance: float = 1e-4,
        simulated_io_ms: float = 0.0,
    ) -> None:
        self.token_budget = token_budget
        self.price_tolerance = price_tolerance
        self.simulated_io_ms = simulated_io_ms
        with catalog_path.open(encoding="utf-8") as f:
            self.catalog_prices = {r["sku"]: float(r["unit_price"]) for r in csv.DictReader(f)}

    def run(self, batch_id: str, orders: list[dict[str, Any]]) -> SubagentReport:
        if self.simulated_io_ms > 0:
            time.sleep(self.simulated_io_ms / 1000.0)
        prompt_tokens = count_tokens(f"Audit batch {batch_id} ({len(orders)} orders) against catalog prices.")
        findings: list[dict[str, Any]] = []
        tokens_used = prompt_tokens
        for order in orders:
            tokens_used += 35
            if tokens_used > self.token_budget:
                return SubagentReport(
                    agent_name=self.name,
                    batch_id=batch_id,
                    status="partial",
                    findings=findings,
                    tokens_used=tokens_used,
                    cost_usd=round((tokens_used / 1_000_000.0) * 0.15, 8),
                    notes="Token budget cap hit mid-batch.",
                )
            for li in order.get("line_items", []):
                cat_price = self.catalog_prices.get(li["sku"])
                if cat_price is None:
                    continue
                billed = float(li["unit_price"])
                if abs(billed - cat_price) > self.price_tolerance:
                    findings.append(
                        {
                            "order_id": order["id"],
                            "customer": order["customer"],
                            "sku": li["sku"],
                            "qty": li["qty"],
                            "catalog_price": cat_price,
                            "billed_price": billed,
                            "delta": round(billed - cat_price, 2),
                        }
                    )
        return SubagentReport(
            agent_name=self.name,
            batch_id=batch_id,
            status="ok",
            findings=findings,
            tokens_used=tokens_used,
            cost_usd=round((tokens_used / 1_000_000.0) * 0.15, 8),
            notes=f"Scanned {len(orders)} orders; detected {len(findings)} price mismatch(es).",
        )


class PolicyAuditor:
    """Scoped subagent auditing orders for SLA delays (>5d) and policy compliance."""

    name = "PolicyAuditor"

    def __init__(self, *, token_budget: int = 12_000, reference_date: str = "2026-12-01", simulated_io_ms: float = 0.0) -> None:
        self.token_budget = token_budget
        self.ref_date = dt.date.fromisoformat(reference_date)
        self.simulated_io_ms = simulated_io_ms

    def run(self, batch_id: str, orders: list[dict[str, Any]]) -> SubagentReport:
        if self.simulated_io_ms > 0:
            time.sleep(self.simulated_io_ms / 1000.0)
        tokens_used = 120
        findings: list[dict[str, Any]] = []
        for order in orders:
            tokens_used += 30
            if tokens_used > self.token_budget:
                return SubagentReport(
                    agent_name=self.name,
                    batch_id=batch_id,
                    status="partial",
                    findings=findings,
                    tokens_used=tokens_used,
                    cost_usd=round((tokens_used / 1_000_000.0) * 0.15, 8),
                    notes="Token budget exceeded.",
                )
            if order.get("status") == "delayed":
                promised = dt.date.fromisoformat(order["promised_date"])
                days_late = (self.ref_date - promised).days
                if days_late > 5:
                    findings.append(
                        {
                            "order_id": order["id"],
                            "customer": order["customer"],
                            "violation": "Delay SLA Clause §4.2 (>5 days overdue)",
                            "days_delayed": days_late,
                        }
                    )
        return SubagentReport(
            agent_name=self.name,
            batch_id=batch_id,
            status="ok",
            findings=findings,
            tokens_used=tokens_used,
            cost_usd=round((tokens_used / 1_000_000.0) * 0.15, 8),
            notes=f"Audited {len(orders)} orders; {len(findings)} SLA violations.",
        )


class Summariser:
    """Aggregates verified pricing & policy findings by customer."""

    name = "Summariser"

    def run(self, pricing_findings: list[dict[str, Any]], policy_findings: list[dict[str, Any]]) -> SubagentReport:
        by_customer: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"pricing_mismatches": [], "policy_violations": []}
        )
        for p in pricing_findings:
            by_customer[p["customer"]]["pricing_mismatches"].append(p["order_id"])
        for v in policy_findings:
            by_customer[v["customer"]]["policy_violations"].append(v["order_id"])

        summary_list = [
            {"customer": cust, **vals} for cust, vals in sorted(by_customer.items())
        ]
        tokens_used = 250 + count_tokens(str(summary_list))
        return SubagentReport(
            agent_name=self.name,
            batch_id="summary",
            status="ok",
            findings=summary_list,
            tokens_used=tokens_used,
            cost_usd=round((tokens_used / 1_000_000.0) * 0.15, 8),
            notes=f"Summarised findings across {len(summary_list)} customers.",
        )
