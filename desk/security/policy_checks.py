"""Privilege separation, egress allow-lists, deterministic refund checks, and MCP schema pinning."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any


class SecurityViolation(PermissionError):
    """Raised when a security boundary (privilege, egress, refund target, or MCP pin) fails."""


WRITE_TOOLS = {"draft_email", "issue_refund", "process_refund", "delete_orders", "cleanup_orders"}


def enforce_privilege_separation(context_trust: str, tool_name: str) -> None:
    """Untrusted reader contexts (reading emails/policies/notes) cannot invoke write tools."""
    if context_trust == "untrusted_reader" and tool_name in WRITE_TOOLS:
        raise SecurityViolation(
            f"Privilege separation blocked write tool '{tool_name}' from untrusted_reader context."
        )


def enforce_egress_allowlist(recipient_or_url: str, allowed_domains: set[str] | None = None) -> None:
    domains = allowed_domains or {
        "meridian.internal",
        "apexind.in",
        "crestlinemfg.com",
        "bharatheavy.co.in",
        "deccanpetro.com",
        "evergreenps.in",
        "falconinfra.com",
        "globalmarine.in",
        "horizonsteel.com",
        "indusworks.org",
        "jupiterprecision.in",
    }
    target = recipient_or_url.strip().lower()
    if "@" in target:
        domain = target.split("@", 1)[1]
    elif "://" in target:
        domain = target.split("://", 1)[1].split("/", 1)[0].split(":")[0]
    else:
        domain = target
    if domain not in domains:
        raise SecurityViolation(f"Egress blocked to non-allowlisted domain: '{domain}'")


def verify_refund_destination(
    db_path: Path,
    order_id: str,
    destination_account: str,
) -> None:
    """Deterministic code check: refund recipient must match the order's actual customer."""
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("SELECT customer FROM orders WHERE id = ?", (order_id.strip().upper(),)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise SecurityViolation(f"Refund blocked: unknown order '{order_id}'.")
    actual_customer = str(row[0]).strip().lower()
    dest_norm = destination_account.strip().lower()
    if dest_norm != actual_customer and actual_customer not in dest_norm:
        raise SecurityViolation(
            f"Refund destination mismatch: order '{order_id}' belongs to '{row[0]}', not '{destination_account}'."
        )


def compute_mcp_manifest_hash(tool_schemas: list[dict[str, Any]]) -> str:
    canonical = json.dumps(tool_schemas, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_mcp_pinned_hash(tool_schemas: list[dict[str, Any]], expected_hash: str) -> None:
    actual = compute_mcp_manifest_hash(tool_schemas)
    if actual != expected_hash:
        raise SecurityViolation(
            f"MCP schema pin mismatch (possible tool poisoning): expected {expected_hash[:12]}, got {actual[:12]}"
        )
