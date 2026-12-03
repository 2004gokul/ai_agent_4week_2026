"""Shared SQLite connection helper and mtime-cached CSV catalog loader."""

from __future__ import annotations

import csv
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

_CATALOG_CACHE: dict[tuple[str, int], tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]] = {}


@contextmanager
def open_sqlite(db_path: Path, *, row_factory: bool = False, check_same_thread: bool = True) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection and guarantee it is closed on exit."""
    conn = sqlite3.connect(db_path, check_same_thread=check_same_thread, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    if row_factory:
        conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def load_catalog_index(catalog_path: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Return (all_rows, by_sku_upper) cached by file path and mtime_ns."""
    resolved = catalog_path.resolve()
    mtime = resolved.stat().st_mtime_ns
    cache_key = (str(resolved), mtime)
    cached = _CATALOG_CACHE.get(cache_key)
    if cached is not None:
        return cached

    rows: list[dict[str, Any]] = []
    by_sku: dict[str, dict[str, Any]] = {}
    with resolved.open(encoding="utf-8") as f:
        for raw in csv.DictReader(f):
            item = {
                "sku": raw["sku"],
                "name": raw["name"],
                "category": raw["category"],
                "unit_price": float(raw["unit_price"]),
                "stock": int(raw["stock"]),
                "specs": raw["specs"],
                "_hay": f"{raw['sku']} {raw['name']} {raw['category']} {raw['specs']}".lower(),
            }
            rows.append(item)
            by_sku[raw["sku"].upper()] = item

    # Evict stale entries for same path before caching
    for k in [k for k in _CATALOG_CACHE if k[0] == str(resolved)]:
        _CATALOG_CACHE.pop(k, None)
    _CATALOG_CACHE[cache_key] = (rows, by_sku)
    return rows, by_sku


def load_catalog_prices(catalog_path: Path) -> dict[str, float]:
    """Return {sku: unit_price} using the cached catalog index."""
    rows, _ = load_catalog_index(catalog_path)
    return {r["sku"]: r["unit_price"] for r in rows}
