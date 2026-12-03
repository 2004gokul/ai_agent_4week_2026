"""Tenant-scoped PostgreSQL customer memory with atomic preference updates."""
import json
from datetime import datetime, timezone
from desk.state import open_state


class SharedCustomerMemoryStore:
    def __init__(self, db_path, tenant_id):
        self.db_path, self.tenant_id = db_path, tenant_id
        with open_state(db_path) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS customer_memory (tenant_id TEXT NOT NULL, customer TEXT NOT NULL, record TEXT NOT NULL, PRIMARY KEY(tenant_id, customer))")
            conn.commit()

    def read(self, customer):
        with open_state(self.db_path) as conn:
            row = conn.execute("SELECT record FROM customer_memory WHERE tenant_id=? AND customer=?", (self.tenant_id, customer.lower().strip())).fetchone()
        return json.loads(row[0]) if row else {"customer": customer, "preferences": {}, "notes": [], "updated_at": None}

    def write(self, customer, preferences=None, note=None):
        key = customer.lower().strip()
        record = {"customer": customer, "preferences": {}, "notes": [], "updated_at": None}
        with open_state(self.db_path) as conn:
            conn.execute("INSERT INTO customer_memory (tenant_id, customer, record) VALUES (?, ?, ?) ON CONFLICT DO NOTHING", (self.tenant_id, key, json.dumps(record)))
            row = conn.execute("SELECT record FROM customer_memory WHERE tenant_id=? AND customer=? FOR UPDATE", (self.tenant_id, key)).fetchone()
            record = json.loads(row[0])
            record["preferences"].update(preferences or {})
            if note:
                record["notes"].append(note)
            record["updated_at"] = datetime.now(timezone.utc).isoformat()
            conn.execute("UPDATE customer_memory SET record=? WHERE tenant_id=? AND customer=?", (json.dumps(record), self.tenant_id, key))
            conn.commit()
        return record

    def update(self, customer, key, value):
        return self.write(customer, {key: value})
