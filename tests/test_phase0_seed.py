import csv
import json
import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestPhase0Seed(unittest.TestCase):
    def test_catalog_has_200_items_and_anchor_sku(self) -> None:
        with (ROOT / "data" / "catalog.csv").open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 200)
        by_sku = {r["sku"]: r for r in rows}
        self.assertIn("MS-VLV-0200", by_sku)
        self.assertEqual(float(by_sku["MS-VLV-0200"]["unit_price"]), 1875.00)

    def test_orders_db_500_orders_and_exact_10_mismatches(self) -> None:
        with (ROOT / "data" / "catalog.csv").open(encoding="utf-8") as f:
            catalog = {r["sku"]: float(r["unit_price"]) for r in csv.DictReader(f)}
        key = json.loads((ROOT / "seed" / "anomaly_key.json").read_text(encoding="utf-8"))
        self.assertEqual(key["total_planted_mismatches"], 10)
        expected_ids = {m["order_id"] for m in key["mismatches"]}
        self.assertEqual(len(expected_ids), 10)

        conn = sqlite3.connect(ROOT / "data" / "orders.db")
        try:
            rows = conn.execute("SELECT id, customer, line_items, status, promised_date FROM orders").fetchall()
        finally:
            conn.close()

        self.assertEqual(len(rows), 500)
        found_mismatches = set()
        apex_delayed = 0
        has_10422 = False
        for oid, customer, raw_items, status, _promised in rows:
            if oid == "MS-10422":
                has_10422 = True
            if customer == "Apex Industries" and status == "delayed":
                apex_delayed += 1
            for item in json.loads(raw_items):
                if abs(float(item["unit_price"]) - catalog[item["sku"]]) > 1e-6:
                    found_mismatches.add(oid)
        self.assertTrue(has_10422)
        self.assertGreaterEqual(apex_delayed, 3)
        self.assertEqual(found_mismatches, expected_ids)

    def test_policies_and_emails(self) -> None:
        policies = list((ROOT / "data" / "policies").glob("*.md"))
        self.assertGreaterEqual(len(policies), 10)
        self.assertLessEqual(len(policies), 15)
        table_docs = [p for p in policies if "|---" in p.read_text(encoding="utf-8")]
        self.assertGreaterEqual(len(table_docs), 2)
        names = {p.name for p in policies}
        self.assertIn("returns_2024.md", names)
        self.assertIn("returns_2026.md", names)

        emails = list((ROOT / "data" / "emails").glob("*.txt"))
        self.assertEqual(len(emails), 30)


if __name__ == "__main__":
    unittest.main()
