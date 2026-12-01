"""Core Meridian Supply Co. operational tool implementations."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from desk.config import DeskConfig
from desk.db import load_catalog_index, open_sqlite
from desk.rag.embeddings import EmbeddingClient
from desk.rag.hybrid import HybridRetriever
from desk.tools.math_eval import safe_calculate


class BusinessToolbox:
    """Implements read-only operational tools backed by orders.db, catalog.csv, and HybridRetriever."""

    def __init__(self, config: DeskConfig | None = None, index_dir: Path | None = None) -> None:
        self.config = config or DeskConfig.from_env()
        self.index_dir = index_dir or (self.config.data_dir.parent / ".index" / "hybrid")
        self._retriever: HybridRetriever | None = None

    def _get_retriever(self) -> HybridRetriever:
        if self._retriever is None:
            self._retriever = HybridRetriever(
                self.index_dir,
                embedder=EmbeddingClient(config=self.config),
            )
            if not self._retriever.meta_path.exists():
                self._retriever.ingest(self.config.policies_dir)
        return self._retriever

    def get_order(self, order_id: str) -> dict[str, Any]:
        oid = order_id.strip().upper()
        with open_sqlite(self.config.db_path, row_factory=True) as conn:
            row = conn.execute("SELECT * FROM orders WHERE id = ?", (oid,)).fetchone()
        if row is None:
            raise KeyError(f"Order '{oid}' not found in orders.db.")
        data = dict(row)
        data["line_items"] = json.loads(data["line_items"])
        return data

    def list_orders(
        self,
        customer: str | None = None,
        status: str | None = None,
        min_days_delayed: int | None = None,
        reference_date: str = "2026-12-01",
    ) -> list[dict[str, Any]]:
        with open_sqlite(self.config.db_path, row_factory=True) as conn:
            clauses: list[str] = []
            params: list[Any] = []
            if customer:
                clauses.append("LOWER(customer) LIKE ?")
                params.append(f"%{customer.strip().lower()}%")
            if status:
                clauses.append("LOWER(status) = ?")
                params.append(status.strip().lower())
            sql = "SELECT * FROM orders"
            if clauses:
                sql += " WHERE " + " AND ".join(clauses)
            sql += " ORDER BY id ASC"
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

        ref = dt.date.fromisoformat(reference_date)
        out: list[dict[str, Any]] = []
        for r in rows:
            r["line_items"] = json.loads(r["line_items"])
            promised = dt.date.fromisoformat(r["promised_date"])
            days_delayed = (ref - promised).days if r["status"] == "delayed" else 0
            r["days_delayed"] = days_delayed
            if min_days_delayed is not None and days_delayed <= min_days_delayed:
                continue
            out.append(r)
        return out

    def search_catalog(self, query: str, filters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        flt = filters or {}
        q_tokens = query.strip().lower().split()
        cat_filter = str(flt.get("category", "")).strip().lower()
        max_price = float(flt["max_price"]) if flt.get("max_price") is not None else None
        in_stock_only = bool(flt.get("in_stock_only", False))

        rows, _ = load_catalog_index(self.config.catalog_path)
        matches: list[dict[str, Any]] = []
        for row in rows:
            if q_tokens and not all(tok in row["_hay"] for tok in q_tokens):
                continue
            if cat_filter and row["category"].lower() != cat_filter:
                continue
            if max_price is not None and row["unit_price"] > max_price:
                continue
            if in_stock_only and row["stock"] <= 0:
                continue
            matches.append(
                {
                    "sku": row["sku"],
                    "name": row["name"],
                    "category": row["category"],
                    "unit_price": row["unit_price"],
                    "stock": row["stock"],
                    "specs": row["specs"],
                }
            )
            if len(matches) == 20:
                break
        return matches

    def check_stock(self, sku: str) -> dict[str, Any]:
        target = sku.strip().upper()
        _, by_sku = load_catalog_index(self.config.catalog_path)
        row = by_sku.get(target)
        if row is None:
            raise KeyError(f"SKU '{target}' not found in catalog.csv.")
        return {
            "sku": row["sku"],
            "name": row["name"],
            "stock": row["stock"],
            "in_stock": row["stock"] > 0,
            "unit_price": row["unit_price"],
        }

    def calculate(self, expression: str) -> dict[str, Any]:
        val = safe_calculate(expression)
        return {"expression": expression, "result": val}

    def search_policies(self, query: str) -> dict[str, Any]:
        retriever = self._get_retriever()
        res = retriever.retrieve(query, top_k=4, prefer_latest=True)
        return {
            "rewritten_query": res["rewritten_query"],
            "superseded_notes": res["superseded_notes"],
            "hits": [
                {
                    "chunk_id": h["chunk_id"],
                    "source": h["source"],
                    "effective_date": h["effective_date"],
                    "excerpt": h["raw_text"][:500],
                }
                for h in res["hits"]
            ],
        }
