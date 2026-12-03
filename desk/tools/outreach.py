"""Deterministic verification boundary shared by every customer-draft entry point."""
from __future__ import annotations

import re

from desk.security.classifiers import classify_input, classify_output
from desk.security.policy_checks import SecurityViolation, enforce_egress_allowlist


def verify_outreach(toolbox, to: str, subject: str, body: str) -> dict:
    enforce_egress_allowlist(to)
    for verdict in (classify_input(subject + "\n" + body), classify_output(body)):
        if not verdict.allowed:
            raise SecurityViolation(verdict.reason)
    order_ids = sorted(set(re.findall(r"\bMS-\d{5}\b", subject + "\n" + body)))
    if not order_ids:
        raise SecurityViolation("Customer drafts must reference a real order ID.")
    stock = {}
    for order_id in order_ids:
        order = toolbox.get_order(order_id)
        for item in order["line_items"]:
            stock[item["sku"]] = toolbox.check_stock(item["sku"])
    policy = toolbox.search_policies("Delay SLA Clause 4.2")
    if not any("4.2" in h["excerpt"] and h["source"] == "sla_delay_apology.md" for h in policy["hits"]):
        raise SecurityViolation("Delay SLA Clause 4.2 could not be verified.")
    if "all items are in stock" in body.lower() and any(not s["in_stock"] for s in stock.values()):
        raise SecurityViolation("Draft contradicts verified warehouse stock.")
    return {"orders": order_ids, "stock": stock, "policy": policy}
