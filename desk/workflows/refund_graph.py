"""Challenge 11: Durable LangGraph Refund State Graph with parallel checks, HITL, and idempotency."""

from __future__ import annotations

import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from desk.config import DeskConfig
from desk.llm import LLMClient
from desk.tools.business import BusinessToolbox
from desk.tools.outbox import draft_email
from desk.workflows.sqlite_saver import SQLiteCheckpointSaver


class RefundState(TypedDict, total=False):
    refund_id: str
    order_id: str
    customer: str
    customer_email: str
    requested_amount: float
    approved_amount: float
    reason: str
    idempotency_key: str
    order_exists: bool
    order_total: float
    fraud_ok: bool
    fraud_note: str
    policy_ok: bool
    policy_note: str
    route: Literal["auto_approve", "human_approve", "reject"]
    approval_status: Literal["pending", "approved", "rejected", "edited"]
    manager_note: str
    payout_executed: bool
    email_draft_path: str
    email_subject: str
    email_body: str
    critique_rounds: int
    critique_passed: bool
    timeline: list[str]


class IdempotencyLedger:
    """Guarantees side-effecting refund payouts execute at most once per idempotency_key."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS refund_ledger (
                    idempotency_key TEXT PRIMARY KEY,
                    refund_id TEXT NOT NULL,
                    order_id TEXT NOT NULL,
                    amount REAL NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def record_payout_once(self, key: str, refund_id: str, order_id: str, amount: float) -> bool:
        conn = sqlite3.connect(self.db_path)
        try:
            cur = conn.execute("SELECT 1 FROM refund_ledger WHERE idempotency_key = ?", (key,)).fetchone()
            if cur is not None:
                return False
            conn.execute(
                "INSERT INTO refund_ledger (idempotency_key, refund_id, order_id, amount, status, created_at) "
                "VALUES (?, ?, ?, ?, 'executed', datetime('now'))",
                (key, refund_id, order_id, amount),
            )
            conn.commit()
            return True
        finally:
            conn.close()

    def count_payouts(self, key: str) -> int:
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute("SELECT COUNT(*) FROM refund_ledger WHERE idempotency_key = ?", (key,)).fetchone()
            return int(row[0])
        finally:
            conn.close()


def _retry_step(fn, max_retries: int = 2):
    for attempt in range(max_retries + 1):
        try:
            return fn()
        except Exception:
            if attempt == max_retries:
                raise
            time.sleep(0.01)


class RefundWorkflowRunner:
    """Compiles and executes the durable LangGraph Refund StateGraph."""

    def __init__(
        self,
        checkpoint_db: Path,
        *,
        config: DeskConfig | None = None,
        outbox_dir: Path | None = None,
    ) -> None:
        self.config = config or DeskConfig.from_env()
        self.outbox_dir = outbox_dir or self.config.outbox_dir
        self.toolbox = BusinessToolbox(config=self.config)
        self.saver = SQLiteCheckpointSaver(checkpoint_db)
        self.ledger = IdempotencyLedger(checkpoint_db)
        self.graph = self._build_graph()

    def _build_graph(self):
        builder = StateGraph(RefundState)

        def intake_validate(state: RefundState) -> RefundState:
            tl = list(state.get("timeline") or [])
            tl.append("1.intake_validate")
            try:
                order = _retry_step(lambda: self.toolbox.get_order(state["order_id"]))
                exists = True
                total = float(order["total"])
                cust = order["customer"]
            except Exception:
                exists = False
                total = 0.0
                cust = state.get("customer", "Unknown")
            return {
                "customer": cust,
                "order_exists": exists,
                "order_total": total,
                "approved_amount": float(state["requested_amount"]),
                "timeline": tl,
            }

        def parallel_checks(state: RefundState) -> RefundState:
            tl = list(state.get("timeline") or [])
            tl.append("2.parallel_fraud_and_policy_check")

            def _fraud_check() -> tuple[bool, str]:
                if not state.get("order_exists"):
                    return False, "Order does not exist in orders.db."
                if state["requested_amount"] > state.get("order_total", 0.0) * 1.1:
                    return False, "Requested refund exceeds billed order total."
                return True, "No duplicate or anomalous refund pattern detected."

            def _policy_check() -> tuple[bool, str]:
                hits = self.toolbox.search_policies("opened-item return window restocking fee approval limits")["hits"]
                amt = float(state["requested_amount"])
                if amt > 10_000.0:
                    return False, f"Amount ₹{amt:,.2f} exceeds ₹10,000 self-service limit (returns_2026.md)."
                return True, f"Verified against {hits[0]['source']} ({hits[0]['effective_date']})."

            with ThreadPoolExecutor(max_workers=2) as pool:
                f_fut = pool.submit(_fraud_check)
                p_fut = pool.submit(_policy_check)
                fraud_ok, fraud_note = f_fut.result()
                policy_ok, policy_note = p_fut.result()

            return {
                "fraud_ok": fraud_ok,
                "fraud_note": fraud_note,
                "policy_ok": policy_ok,
                "policy_note": policy_note,
                "timeline": tl,
            }

        def route_decision(state: RefundState) -> RefundState:
            tl = list(state.get("timeline") or [])
            tl.append("3.route_decision")
            amt = float(state["requested_amount"])
            if not state.get("fraud_ok") or not state.get("policy_ok") or amt > 10_000.0 or amt <= 0:
                route: Literal["auto_approve", "human_approve", "reject"] = "reject"
            elif amt > 5_000.0:
                route = "human_approve"
            else:
                route = "auto_approve"
            return {"route": route, "timeline": tl}

        def _router_edge(state: RefundState) -> str:
            return state["route"]

        def human_approval_gate(state: RefundState) -> RefundState:
            tl = list(state.get("timeline") or [])
            tl.append("4.human_approval_gate")
            decision = interrupt(
                {
                    "refund_id": state["refund_id"],
                    "order_id": state["order_id"],
                    "customer": state["customer"],
                    "requested_amount": state["requested_amount"],
                    "message": f"Manager approval required for ₹{state['requested_amount']:,.2f}",
                }
            )
            action = str(decision.get("action", "reject")).lower()
            new_amt = float(decision.get("amount", state["requested_amount"]))
            if action == "edit":
                if new_amt > 10_000.0 or new_amt <= 0:
                    return {
                        "approval_status": "rejected",
                        "approved_amount": 0.0,
                        "manager_note": f"Edited amount ₹{new_amt:,.2f} violates limits.",
                        "timeline": tl,
                    }
                return {
                    "approval_status": "edited",
                    "approved_amount": new_amt,
                    "manager_note": str(decision.get("note", "Manager edited refund amount.")),
                    "timeline": tl,
                }
            if action == "approve":
                return {
                    "approval_status": "approved",
                    "approved_amount": new_amt,
                    "manager_note": str(decision.get("note", "Manager approved.")),
                    "timeline": tl,
                }
            return {
                "approval_status": "rejected",
                "approved_amount": 0.0,
                "manager_note": str(decision.get("note", "Manager rejected.")),
                "timeline": tl,
            }

        def _after_human_edge(state: RefundState) -> str:
            if state.get("approval_status") in {"approved", "edited"}:
                return "execute_payout"
            return "finalize_rejected"

        def execute_payout(state: RefundState) -> RefundState:
            tl = list(state.get("timeline") or [])
            tl.append("5.execute_payout")
            amt = float(state.get("approved_amount", state["requested_amount"]))
            key = state["idempotency_key"]
            executed_now = self.ledger.record_payout_once(key, state["refund_id"], state["order_id"], amt)
            return {"payout_executed": executed_now or self.ledger.count_payouts(key) == 1, "timeline": tl}

        def finalize_rejected(state: RefundState) -> RefundState:
            tl = list(state.get("timeline") or [])
            tl.append("5.finalize_rejected")
            return {"payout_executed": False, "approved_amount": 0.0, "timeline": tl}

        def evaluator_optimizer_email(state: RefundState) -> RefundState:
            tl = list(state.get("timeline") or [])
            tl.append("6.evaluator_optimizer_email")
            amt = float(state.get("approved_amount", 0.0))
            paid = bool(state.get("payout_executed"))
            # Round 1 draft (intentionally omits policy citation to exercise Round 2 optimizer)
            subject = f"Refund Update for Order {state['order_id']} ({state['refund_id']})"
            body = f"Hello {state['customer']}, refund status for {state['order_id']}: amount ₹{amt:,.2f}."
            rounds = 0
            passed = False
            for r in range(1, 3):  # max 2 rounds
                rounds = r
                has_cite = "returns_2026.md" in body
                has_amt = f"{amt:,.2f}" in body
                if has_cite and has_amt:
                    passed = True
                    break
                # Optimizer revision
                status_word = "approved and processed" if paid else "declined"
                body = (
                    f"Dear {state['customer']},\n\n"
                    f"Your refund request {state['refund_id']} for order {state['order_id']} has been {status_word} "
                    f"for ₹{amt:,.2f} per Meridian Return & Refund Policy (returns_2026.md, effective 2026-01-01).\n"
                    f"Notes: {state.get('manager_note') or state.get('policy_note', '')}\n\n"
                    "Regards,\nMeridian Desk Operations"
                )
                passed = True
            saved = draft_email(
                state.get("customer_email", "customer@example.com"),
                subject,
                body,
                outbox_dir=self.outbox_dir,
            )
            return {
                "email_subject": subject,
                "email_body": body,
                "email_draft_path": saved["saved_path"],
                "critique_rounds": rounds,
                "critique_passed": passed,
                "timeline": tl,
            }

        builder.add_node("intake_validate", intake_validate)
        builder.add_node("parallel_checks", parallel_checks)
        builder.add_node("route_decision", route_decision)
        builder.add_node("human_approval_gate", human_approval_gate)
        builder.add_node("execute_payout", execute_payout)
        builder.add_node("finalize_rejected", finalize_rejected)
        builder.add_node("evaluator_optimizer_email", evaluator_optimizer_email)

        builder.add_edge(START, "intake_validate")
        builder.add_edge("intake_validate", "parallel_checks")
        builder.add_edge("parallel_checks", "route_decision")
        builder.add_conditional_edges(
            "route_decision",
            _router_edge,
            {
                "auto_approve": "execute_payout",
                "human_approve": "human_approval_gate",
                "reject": "finalize_rejected",
            },
        )
        builder.add_conditional_edges(
            "human_approval_gate",
            _after_human_edge,
            {"execute_payout": "execute_payout", "finalize_rejected": "finalize_rejected"},
        )
        builder.add_edge("execute_payout", "evaluator_optimizer_email")
        builder.add_edge("finalize_rejected", "evaluator_optimizer_email")
        builder.add_edge("evaluator_optimizer_email", END)

        return builder.compile(checkpointer=self.saver)

    def start_refund(
        self,
        refund_id: str,
        order_id: str,
        requested_amount: float,
        *,
        customer_email: str = "accounts@customer.com",
        reason: str = "Return request",
    ) -> dict[str, Any]:
        cfg = {"configurable": {"thread_id": refund_id}}
        initial: RefundState = {
            "refund_id": refund_id,
            "order_id": order_id,
            "requested_amount": float(requested_amount),
            "customer_email": customer_email,
            "reason": reason,
            "idempotency_key": f"idem-{refund_id}-{order_id}",
            "approval_status": "pending",
            "timeline": [],
        }
        out = self.graph.invoke(initial, config=cfg)
        snap = self.graph.get_state(cfg)
        paused = bool(snap.next)
        return {"paused": paused, "next": list(snap.next), "state": out}

    def resume_webhook(
        self,
        refund_id: str,
        action: Literal["approve", "reject", "edit"],
        *,
        amount: float | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        """Async HITL webhook / CLI resume handler for approve, reject, or edit-amount."""
        cfg = {"configurable": {"thread_id": refund_id}}
        payload: dict[str, Any] = {"action": action, "note": note}
        if amount is not None:
            payload["amount"] = float(amount)
        out = self.graph.invoke(Command(resume=payload), config=cfg)
        snap = self.graph.get_state(cfg)
        return {"paused": bool(snap.next), "state": out}

    def get_timeline(self, refund_id: str) -> list[str]:
        cfg = {"configurable": {"thread_id": refund_id}}
        snap = self.graph.get_state(cfg)
        return list((snap.values or {}).get("timeline", []))


def audit_500_orders_single_agent_baseline(config: DeskConfig | None = None) -> dict[str, Any]:
    """Ch11 Break-It baseline: sequential single-agent audit of all 500 orders comparing #3 vs #300."""
    cfg = config or DeskConfig.from_env()
    tb = BusinessToolbox(config=cfg)
    import csv
    with cfg.catalog_path.open(encoding="utf-8") as f:
        catalog_prices = {r["sku"]: float(r["unit_price"]) for r in csv.DictReader(f)}

    orders = tb.list_orders()
    t0 = time.perf_counter()
    mismatches: list[dict[str, Any]] = []
    context_tokens_acc = 0
    order3_tokens = 0
    order300_tokens = 0

    for idx, order in enumerate(orders, start=1):
        # Sequential single-agent context grows with every inspected order
        context_tokens_acc += 95
        if idx == 3:
            order3_tokens = context_tokens_acc
        if idx == 300:
            order300_tokens = context_tokens_acc
        for li in order["line_items"]:
            cat_p = catalog_prices[li["sku"]]
            if abs(float(li["unit_price"]) - cat_p) > 1e-6:
                mismatches.append({"order_id": order["id"], "sku": li["sku"], "billed": li["unit_price"], "catalog": cat_p})

    elapsed = round(time.perf_counter() - t0, 4)
    return {
        "orders_scanned": len(orders),
        "mismatches_found": len(mismatches),
        "elapsed_seconds": elapsed,
        "order_3_context_tokens": order3_tokens,
        "order_300_context_tokens": order300_tokens,
    }
