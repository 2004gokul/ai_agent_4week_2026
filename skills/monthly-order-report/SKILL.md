---
name: monthly-order-report
description: Aggregate order volume, revenue, and delay counts from orders.db using the bundled reporting script.
---

# Monthly Order Report Procedure

1. Execute `scripts/report.py` inside the isolated sandbox against the read-only data mount.
2. Summarize total revenue, top customers, and delayed order count.
