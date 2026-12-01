---
name: delay-apology
description: Handle delayed customer orders (>5 days past promised date) with stock checks and Delay SLA Clause 4.2 apology emails.
---

# Delay Apology Procedure

1. Query delayed orders (`list_orders` with `min_days_delayed=5`).
2. For every line item SKU, call `check_stock` to confirm warehouse availability.
3. Retrieve Delay SLA Clause §4.2 via `search_policies`.
4. Draft customer apology via `draft_email` offering complimentary FedEx Industrial upgrade.
