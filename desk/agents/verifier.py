"""Independent Verifier subagent validating worker findings against ground truth DB & catalog."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from desk.db import load_catalog_prices, open_sqlite
from desk.llm import estimate_cost
from desk.schemas import SubagentReport


class VerifierAgent:
    """Independently cross-checks PricingAuditor findings against orders.db + catalog.csv."""

    name = "Verifier"

    def __init__(self, db_path: Path, catalog_path: Path) -> None:
        self.db_path = db_path
        self.catalog_prices = load_catalog_prices(catalog_path)

    def verify(self, candidate_mismatches: list[dict[str, Any]]) -> SubagentReport:
        with open_sqlite(self.db_path) as conn:
            rows = conn.execute("SELECT id, line_items FROM orders").fetchall()

        orders_by_id = {oid: json.loads(raw) for oid, raw in rows}
        verified: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []

        for item in candidate_mismatches:
            oid = item["order_id"]
            sku = item["sku"]
            cat_price = self.catalog_prices.get(sku)
            lines = orders_by_id.get(oid, [])
            matched_line = next((li for li in lines if li["sku"] == sku), None)
            if cat_price is not None and matched_line is not None and abs(float(matched_line["unit_price"]) - cat_price) > 1e-6:
                verified.append(item)
            else:
                rejected.append(item)

        tokens_used = 180 + len(candidate_mismatches) * 20
        return SubagentReport(
            agent_name=self.name,
            batch_id="verify-all",
            status="ok" if not rejected else "partial",
            findings=verified,
            tokens_used=tokens_used,
            cost_usd=estimate_cost(tokens_used, 0, "gpt-4o-mini"),
            notes=f"Verified {len(verified)} mismatch(es), rejected {len(rejected)} false positive(s).",
        )
