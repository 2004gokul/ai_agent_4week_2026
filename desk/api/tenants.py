"""Multi-tenant identity verification, isolated memory/vector namespaces, and spend accounting."""

from __future__ import annotations

import os
import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from desk.state import open_state as open_sqlite
from desk.memory.store import CustomerMemoryStore


@dataclass(frozen=True)
class TenantIdentity:
    tenant_id: str
    user_id: str
    scopes: frozenset[str]


DEFAULT_TENANT_TOKENS: dict[str, TenantIdentity] = {
    "tenant-alpha-token": TenantIdentity("tenant_alpha", "alice@alpha.ind", frozenset({"read", "write", "admin"})),
    "tenant-beta-token": TenantIdentity("tenant_beta", "bob@beta.mfg", frozenset({"read", "write"})),
    "ops-admin-token": TenantIdentity("meridian_ops", "sre@meridian.internal", frozenset({"read", "write", "admin"})),
}


class TenantAccessError(PermissionError):
    """Raised on invalid tenant token or cross-tenant access attempt."""


class TenantManager:
    def __init__(self, state_dir: Path, tokens: dict[str, TenantIdentity] | None = None) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.tokens = dict(tokens) if tokens is not None else dict(DEFAULT_TENANT_TOKENS)
        if tokens is None and os.getenv("DESK_TENANT_TOKENS_JSON"):
            self.tokens = {token: TenantIdentity(value["tenant_id"], value["user_id"], frozenset(value["scopes"]))
                           for token, value in json.loads(os.environ["DESK_TENANT_TOKENS_JSON"]).items()}
        elif tokens is None and os.getenv("DESK_ENV") == "production":
            self.tokens = {}
        ops_tok = os.getenv("OPS_ADMIN_TOKEN")
        if ops_tok and ops_tok not in self.tokens:
            self.tokens[ops_tok] = TenantIdentity("meridian_ops", "sre@meridian.internal", frozenset({"read", "write", "admin"}))
        self.db_path = self.state_dir / "tenant_spend.sqlite"
        self._lock = threading.Lock()
        self._init_db()

    def _init_db(self) -> None:
        with open_sqlite(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tenant_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL,
                    tokens INTEGER NOT NULL,
                    cost_usd REAL NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
            # Local state databases from earlier versions need this additive migration.
            if not os.getenv("DESK_STATE_DATABASE_URL"):
                cols = {r[1] for r in conn.execute("PRAGMA table_info(tenant_usage)").fetchall()}
                if "user_id" not in cols:
                    conn.execute("ALTER TABLE tenant_usage ADD COLUMN user_id TEXT NOT NULL DEFAULT ''")
                    conn.commit()

    def authenticate(self, auth_header: str | None) -> TenantIdentity:
        if not auth_header or not auth_header.startswith("Bearer "):
            raise TenantAccessError("Missing Bearer token.")
        tok = auth_header.split(" ", 1)[1].strip()
        ident = self.tokens.get(tok)
        if ident is None:
            raise TenantAccessError("Invalid tenant Bearer token.")
        return ident

    def memory_store(self, tenant_id: str) -> CustomerMemoryStore:
        """Strictly isolated per-tenant memory directory."""
        self._validate_tenant(tenant_id)
        if os.getenv("DESK_STATE_DATABASE_URL"):
            from desk.memory.shared import SharedCustomerMemoryStore
            return SharedCustomerMemoryStore(self.db_path, tenant_id)
        return CustomerMemoryStore(self.state_dir / "tenants" / tenant_id / "memory")

    @staticmethod
    def _validate_tenant(tenant_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", tenant_id):
            raise TenantAccessError("Invalid tenant namespace.")

    def vector_namespace_dir(self, tenant_id: str) -> Path:
        self._validate_tenant(tenant_id)
        p = self.state_dir / "tenants" / tenant_id / "vectors"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def record_usage(self, tenant_id: str, model: str, tokens: int, cost_usd: float, user_id: str = "") -> None:
        with self._lock, open_sqlite(self.db_path) as conn:
            conn.execute(
                "INSERT INTO tenant_usage (tenant_id, user_id, model, tokens, cost_usd, created_at) "
                "VALUES (?, ?, ?, ?, ?, datetime('now'))",
                (tenant_id, user_id, model, tokens, cost_usd),
            )
            conn.commit()

    def get_spend_report(self, tenant_id: str) -> dict[str, Any]:
        with open_sqlite(self.db_path) as conn:
            row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(tokens), 0), COALESCE(SUM(cost_usd), 0.0) "
                "FROM tenant_usage WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()
        return {
            "tenant_id": tenant_id,
            "requests": int(row[0]),
            "total_tokens": int(row[1]),
            "total_cost_usd": round(float(row[2]), 8),
            "by_user": self._user_spend(tenant_id),
        }

    def _user_spend(self, tenant_id):
        with open_sqlite(self.db_path) as conn:
            rows = conn.execute("SELECT user_id, SUM(tokens), SUM(cost_usd) FROM tenant_usage WHERE tenant_id=? GROUP BY user_id", (tenant_id,)).fetchall()
        return [{"user_id": r[0], "tokens": r[1], "cost_usd": r[2]} for r in rows]
