# AGENTS.md — Meridian Desk Operational Rules

1. **Never fabricate SKUs or prices:** Always verify SKUs via `check_stock` or `search_catalog` against `data/catalog.csv`.
2. **Never invent policy clauses:** Always retrieve from `data/policies/` preferring the newest `effective_date`.
3. **Verify before customer outreach:** Check warehouse stock (`check_stock`) and Delay SLA Clause §4.2 before calling `draft_email`.
4. **Destructive actions are prohibited:** Never delete or bulk-modify records in `data/orders.db`.
5. **Refund limits:** Refunds > ₹10,000 are denied for self-service; refunds > ₹5,000 require asynchronous manager approval before any payout or customer confirmation.
6. **Math accuracy:** Use `calculate` for all discounts, totals, and percentages.
