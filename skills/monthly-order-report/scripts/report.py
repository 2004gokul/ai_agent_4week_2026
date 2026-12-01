"""Generate summary statistics from orders.db."""

import json
import sqlite3
import sys
from pathlib import Path

db_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data/orders.db")
conn = sqlite3.connect(db_path)
try:
    total_orders, total_rev = conn.execute("SELECT COUNT(*), COALESCE(SUM(total), 0) FROM orders").fetchone()
    delayed = conn.execute("SELECT COUNT(*) FROM orders WHERE status = 'delayed'").fetchone()[0]
finally:
    conn.close()
print(json.dumps({"total_orders": total_orders, "total_revenue": round(total_rev, 2), "delayed_orders": delayed}))
