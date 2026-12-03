"""Shared control-plane database; PostgreSQL in deployments, SQLite for local use.

Operational orders.db is deliberately never redirected or mutated here.
"""
from __future__ import annotations

import os
import re
from contextlib import contextmanager

from desk.db import open_sqlite


class PostgresConnection:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        sql = sql.replace("?", "%s").replace("datetime('now')", "CAST(CURRENT_TIMESTAMP AS TEXT)")
        sql = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
        sql = re.sub(r"\bBLOB\b", "BYTEA", sql)
        if "INSERT OR IGNORE" in sql:
            sql = sql.replace("INSERT OR IGNORE", "INSERT") + " ON CONFLICT DO NOTHING"
        if sql.strip().upper() == "BEGIN IMMEDIATE":
            sql = "BEGIN"
        return self.conn.execute(sql, params)

    def commit(self):
        self.conn.commit()


@contextmanager
def open_state(db_path, *, row_factory=False, check_same_thread=True):
    url = os.getenv("DESK_STATE_DATABASE_URL")
    if url:
        import psycopg
        from psycopg.rows import dict_row, tuple_row
        with psycopg.connect(url, row_factory=dict_row if row_factory else tuple_row) as conn:
            yield PostgresConnection(conn)
    else:
        with open_sqlite(db_path, row_factory=row_factory, check_same_thread=check_same_thread) as conn:
            yield conn
