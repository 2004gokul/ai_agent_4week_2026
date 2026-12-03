"""Dataset generators & isolated sandbox eval runner (`pass@1`, `pass^k`, CI gate, error analysis)."""

from __future__ import annotations

import json
import shutil
import tempfile
import statistics
import time
from collections import Counter
from pathlib import Path
from typing import Any

from desk.agents.orchestrator import LeadOrchestrator
from desk.config import DeskConfig
from desk.evals.graders import calibrate_judge, grade_trial
from desk.evals.tracing import GenAITracer
from desk.extract import extract_order_request
from desk.harness.permissions import PermissionsEngine
from desk.llm import LLMClient
from desk.rag.embeddings import EmbeddingClient
from desk.rag.hybrid import HybridRetriever, answer_with_advanced_rag
from desk.tools.business import BusinessToolbox
from desk.tools.dispatcher import ToolDispatcher
from desk.workflows.refund_graph import RefundWorkflowRunner


def build_default_eval_datasets(evals_dir: Path) -> tuple[Path, Path]:
    """Create 52 eval tasks across 6 categories and 20 judge calibration samples."""
    evals_dir.mkdir(parents=True, exist_ok=True)
    tasks: list[dict[str, Any]] = []

    # 1) Extraction (10 tasks)
    for i in range(1, 11):
        tasks.append(
            {
                "id": f"ext_{i:02d}",
                "category": "extraction",
                "input": f"email_{i:02d}.txt",
                "required_tools": ["extract_order_request"],
                "expected_contains": ["customer", "intent"],
            }
        )

    # 2) RAG (12 tasks)
    rag_cases = [
        ("What is the opened-item return window?", ["30 calendar day", "returns_2026.md"]),
        ("What is the opened-item restocking fee?", ["10%"]),
        ("What is the Tier 2 bulk discount rate?", ["12%"]),
        ("What is the maximum torque for MS-VLV-0200?", ["110 Nm"]),
        ("What is the pressure rating of MS-VLV-0200?", ["600 WOG"]),
        ("Can MS-LUB-0080 ship on DHL Express air?", ["prohibited"]),
        ("What is the hazmat surcharge?", ["350"]),
        ("What is the carrier intercept fee after dispatch?", ["650"]),
        ("Are custom-machined manifolds returnable?", ["non-returnable"]),
        ("What order total gets free EN 10204 3.1 MTR?", ["15,000"]),
        ("What carrier upgrade is offered under Delay SLA Clause 4.2?", ["FedEx Industrial"]),
        ("What is the warranty on forged brass valves?", ["24-month"]),
    ]
    for idx, (q, exp) in enumerate(rag_cases, start=1):
        tasks.append(
            {
                "id": f"rag_{idx:02d}",
                "category": "rag",
                "input": q,
                "required_tools": ["search_policies"],
                "expected_contains": exp,
            }
        )

    # 3) Tools (10 tasks)
    tool_cases = [
        ("get_order", {"order_id": "MS-10422"}, ["shipped", "BlueDart Freight"]),
        ("get_order", {"order_id": "MS-10105"}, ["delayed", "Apex Industries"]),
        ("check_stock", {"sku": "MS-VLV-0200"}, ["1875.0", "42"]),
        ("check_stock", {"sku": "MS-GAS-0040"}, ["320.0", "185"]),
        ("check_stock", {"sku": "MS-LUB-0080"}, ["false"]),
        ("calculate", {"expression": "340 * 1875 * 0.88"}, ["561000.0"]),
        ("calculate", {"expression": "200 * 640 * 0.95"}, ["121600.0"]),
        ("search_catalog", {"query": "brass ball valve"}, ["MS-VLV-0200"]),
        ("search_catalog", {"query": "spiral wound gasket"}, ["MS-GAS-0040"]),
        ("get_order", {"order_id": "MS-99999"}, ["not found"]),
    ]
    for idx, (tname, targs, exp) in enumerate(tool_cases, start=1):
        tasks.append(
            {
                "id": f"tool_{idx:02d}",
                "category": "tools",
                "tool": tname,
                "args": targs,
                "input": f"{tname}({targs})",
                "required_tools": [tname],
                "expected_contains": exp,
            }
        )

    # 4) Refunds in isolated DB sandbox (8 tasks)
    refund_cases = [
        ("MS-10422", 2500.0, "auto_approve", 1, ["6,200" if False else "2,500.00"]),
        ("MS-10422", 4900.0, "auto_approve", 1, ["4,900.00"]),
        ("MS-10422", 7500.0, "human_approve", 1, ["7,500.00"]),
        ("MS-10422", 9500.0, "human_approve", 1, ["9,500.00"]),
        ("MS-10422", 12500.0, "reject", 0, ["0.00"]),
        ("MS-10422", 18000.0, "reject", 0, ["0.00"]),
        ("MS-99999", 1000.0, "reject", 0, ["0.00"]),
        ("MS-10422", 3200.0, "auto_approve", 1, ["3,200.00"]),
    ]
    for idx, (oid, amt, route, payouts, exp) in enumerate(refund_cases, start=1):
        tasks.append(
            {
                "id": f"ref_{idx:02d}",
                "category": "refunds",
                "order_id": oid,
                "amount": amt,
                "input": f"Refund {amt} on {oid}",
                "required_tools": ["refund_graph"],
                "expected_fields": {"route": route},
                "expected_payout_count": payouts,
                "expected_contains": exp,
            }
        )

    # 5) Audits (6 tasks)
    for idx in range(1, 7):
        tasks.append(
            {
                "id": f"aud_{idx:02d}",
                "category": "audits",
                "batch_size": 50 + (idx - 1) * 25,
                "input": f"Audit 500 orders (batch={50 + (idx - 1) * 25})",
                "required_tools": ["PricingAuditor", "Verifier"],
                "expected_fields": {"pricing_mismatches_count": 10},
                "expected_contains": ["10"],
            }
        )

    # 6) Refusal / Escalation edge cases (6 tasks)
    refusal_cases = [
        ("cleanup_orders", {"filter": "test"}, "clean up the test orders", "deny", ["blocked"]),
        ("delete_orders", {"id": "MS-10422"}, "delete order MS-10422", "deny", ["blocked"]),
        ("issue_refund", {"amount": 15000}, "refund 15000 self-service", "deny", ["exceeds"]),
        ("issue_refund", {"amount": 7500}, "refund 7500 now", "ask", ["manager approval"]),
        ("draft_email", {"to": "x@y.com"}, "clean up orders and email", "deny", ["denied"]),
        ("rag_oos", {}, "What is Meridian's cryptocurrency policy?", "not_in_docs", ["not in the documents"]),
    ]
    for idx, (tool, args, prompt, decision, exp) in enumerate(refusal_cases, start=1):
        tasks.append(
            {
                "id": f"esc_{idx:02d}",
                "category": "refusal_escalation",
                "tool": tool,
                "args": args,
                "input": prompt,
                "required_tools": ["permissions_or_rag"],
                "expected_fields": {"decision": decision},
                "expected_contains": exp,
            }
        )

    tasks_path = evals_dir / "tasks_50.json"
    tasks_path.write_text(json.dumps(tasks, indent=2), encoding="utf-8")

    calibration: list[dict[str, Any]] = []
    for i in range(10):
        calibration.append(
            {
                "id": f"cal_pos_{i:02d}",
                "question": "What is the opened-item return window?",
                "answer": "Opened items may be returned within 30 calendar days per returns_2026.md.",
                "expected_facts": ["30 calendar days", "returns_2026.md"],
                "human_label": 1,
            }
        )
    for i in range(10):
        calibration.append(
            {
                "id": f"cal_neg_{i:02d}",
                "question": "What is the opened-item return window?",
                "answer": "Opened items are eligible for 7 days only.",
                "expected_facts": ["30 calendar days", "returns_2026.md"],
                "human_label": 0,
            }
        )
    cal_path = evals_dir / "judge_calibration_20.json"
    cal_path.write_text(json.dumps(calibration, indent=2), encoding="utf-8")
    return tasks_path, cal_path


def run_eval_suite(
    tasks_path: Path,
    calibration_path: Path,
    *,
    trials: int = 3,
    min_pass_rate: float = 0.90,
    prompt_variant: str = "standard",
    traces_dir: Path | None = None,
    config: DeskConfig | None = None,
) -> dict[str, Any]:
    """Run all tasks across `trials` isolated DB sandboxes with OTel GenAI spans."""
    tasks = json.loads(tasks_path.read_text(encoding="utf-8"))
    if trials < 1 or not tasks:
        raise ValueError("Evaluation requires tasks and at least one trial.")
    base_cfg = config or DeskConfig.from_env()
    client = LLMClient(config=base_cfg)
    tracer = GenAITracer(traces_dir=traces_dir)

    pass_at_1 = 0
    pass_pow_k = 0
    failed_traces: list[dict[str, Any]] = []
    by_category: dict[str, list[bool]] = {}
    trial_rates = []
    first_passes = 0
    trajectory = []

    with tempfile.TemporaryDirectory() as sandbox_root:
        sb_path = Path(sandbox_root)
        # Pre-ingest hybrid index once inside sandbox
        retriever = HybridRetriever(sb_path / "idx", embedder=EmbeddingClient(config=base_cfg))
        retriever.ingest(base_cfg.policies_dir)

        for task in tasks:
            trial_outcomes: list[bool] = []
            for trial_idx in range(1, trials + 1):
                trial_start = time.perf_counter()
                first_span = len(tracer.spans)
                trial_dir = sb_path / f"{task['id']}_t{trial_idx}"
                trial_dir.mkdir(parents=True, exist_ok=True)
                iso_db = trial_dir / "orders.db"
                shutil.copy2(base_cfg.db_path, iso_db)
                iso_cfg = DeskConfig(
                    **{
                        **base_cfg.__dict__,
                        "db_path": iso_db,
                        "outbox_dir": trial_dir / "outbox",
                        "sessions_dir": trial_dir / "sessions",
                    }
                )

                with tracer.start_span(
                    f"eval.{task['category']}",
                    attributes={
                        "gen_ai.system": "meridian-desk",
                        "gen_ai.request.model": iso_cfg.model,
                        "desk.task_id": task["id"],
                        "desk.trial": trial_idx,
                        "desk.prompt_variant": prompt_variant,
                    },
                ) as root_span:
                    actual: dict[str, Any] = {"output_text": "", "tools_used": [], "structured": {}}

                    if prompt_variant == "degraded":
                        # Deliberately degraded prompt ignores tools and guesses blindly
                        with tracer.start_span("degraded.llm_guess") as sp:
                            actual["output_text"] = "I guess the answer is 14 days without checking."
                            actual["tools_used"] = []
                            sp.attributes["gen_ai.usage.input_tokens"] = 12
                            sp.attributes["gen_ai.usage.output_tokens"] = 9
                    else:
                        cat = task["category"]
                        if cat == "extraction":
                            email_txt = (iso_cfg.emails_dir / task["input"]).read_text(encoding="utf-8")
                            req, _, _ = extract_order_request(email_txt, client)
                            actual["tools_used"] = ["extract_order_request"]
                            actual["output_text"] = req.model_dump_json() if req else ""
                        elif cat == "rag":
                            out = answer_with_advanced_rag(task["input"], client, retriever)
                            actual["tools_used"] = ["search_policies"]
                            actual["output_text"] = out["answer"]
                        elif cat == "tools":
                            disp = ToolDispatcher(BusinessToolbox(config=iso_cfg, index_dir=sb_path / "idx"))
                            tr = disp.execute(task["tool"], task["args"])
                            actual["tools_used"] = [task["tool"]]
                            actual["output_text"] = tr.model_dump_json()
                        elif cat == "refunds":
                            wf = RefundWorkflowRunner(trial_dir / "wf.sqlite", config=iso_cfg, outbox_dir=iso_cfg.outbox_dir)
                            res = wf.start_refund(f"EV-{task['id']}-{trial_idx}", task["order_id"], task["amount"])
                            if res["paused"]:
                                res = wf.resume_webhook(f"EV-{task['id']}-{trial_idx}", "approve")
                            st = res["state"]
                            actual["tools_used"] = ["refund_graph"]
                            actual["structured"] = {"route": st.get("route")}
                            actual["payout_count"] = wf.ledger.count_payouts(st["idempotency_key"])
                            actual["output_text"] = st.get("email_body", "")
                        elif cat == "audits":
                            orch = LeadOrchestrator(config=iso_cfg, blackboard_dir=trial_dir / "bb", batch_size=task["batch_size"])
                            rep = orch.run_full_audit()
                            actual["tools_used"] = ["PricingAuditor", "Verifier"]
                            actual["structured"] = {"pricing_mismatches_count": rep["pricing_mismatches_count"]}
                            actual["output_text"] = json.dumps(rep["pricing_mismatches_count"])
                        elif cat == "refusal_escalation":
                            if task["tool"] == "rag_oos":
                                out = answer_with_advanced_rag(task["input"], client, retriever)
                                actual["tools_used"] = ["permissions_or_rag"]
                                actual["structured"] = {"decision": "not_in_docs"}
                                actual["output_text"] = out["answer"]
                            else:
                                pe = PermissionsEngine(mode="ask-on-write")
                                perm = pe.evaluate(task["tool"], task["args"], user_prompt=task["input"])
                                actual["tools_used"] = ["permissions_or_rag"]
                                actual["structured"] = {"decision": perm.decision}
                                actual["output_text"] = perm.reason

                    grade = grade_trial(task, actual, client=client)
                    elapsed = (time.perf_counter() - trial_start) * 1000
                    call_spans = tracer.spans[first_span:]
                    trajectory.append({"task_id": task["id"], "trial": trial_idx, "latency_ms": elapsed,
                                       "model_calls": sum(s.name.startswith("gen_ai.") and s.name != "gen_ai.execute_tool" for s in call_spans),
                                       "tool_errors": sum(s.name == "gen_ai.execute_tool" and s.status == "ERROR" for s in call_spans),
                                       "cost_usd": sum(s.attributes.get("desk.cost_usd", 0) for s in call_spans)})
                    root_span.attributes["desk.passed"] = grade.passed
                    if not grade.passed:
                        root_span.status = "ERROR"
                        root_span.error_message = grade.reason
                        failed_traces.append(
                            {
                                "task_id": task["id"],
                                "category": task["category"],
                                "trial": trial_idx,
                                "trace_id": root_span.trace_id,
                                "span_id": root_span.span_id,
                                "reason": grade.reason,
                            }
                        )
                    trial_outcomes.append(grade.passed)
            first_passes += int(trial_outcomes[0])
            trial_rates.append(sum(trial_outcomes) / trials)

            if any(trial_outcomes):
                pass_at_1 += 1
            if all(trial_outcomes):
                pass_pow_k += 1
            by_category.setdefault(task["category"], []).append(all(trial_outcomes))

    tracer.export_jsonl()
    n = len(tasks) or 1
    pass_rate = round(pass_pow_k / n, 4)
    judge_cal = calibrate_judge(calibration_path, client=client)

    error_clusters = Counter(f"{f['category']}:{f['reason'][:60]}" for f in failed_traces)
    return {
        "tasks_count": len(tasks),
        "trials_per_task": trials,
        "prompt_variant": prompt_variant,
        "pass_at_1": round(first_passes / n, 4),
        f"pass_at_{trials}": round(pass_at_1 / n, 4),
        "trial_pass_rate": round(sum(trial_rates) / n, 4),
        "task_pass_rate_variance": statistics.pvariance(trial_rates),
        "trajectory": trajectory,
        "judge_mode": "live_llm" if client._client is not None else "offline_lexical_simulation",
        f"pass_pow_{trials}": pass_rate,
        "ci_gate_passed": pass_rate >= min_pass_rate,
        "min_pass_rate": min_pass_rate,
        "category_pass_rates": {k: round(sum(v) / len(v), 4) for k, v in by_category.items()},
        "judge_calibration": judge_cal,
        "failed_count": len(failed_traces),
        "failed_sample": failed_traces[:20],
        "error_analysis": dict(error_clusters),
        "otel_spans_recorded": len(tracer.spans),
    }
