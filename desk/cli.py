"""CLI entrypoint for Meridian Desk."""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path
import click

from desk.agent.loop import run_agent_loop
from desk.agents.orchestrator import LeadOrchestrator
from desk.api.app import create_app
from desk.chat import ChatSession
from desk.config import DeskConfig
from desk.evals.runner import build_default_eval_datasets, run_eval_suite
from desk.extract import count_hallucinated_skus, process_email_batch, score_extraction_accuracy
from desk.harness.event_log import DurableEventLog
from desk.harness.runtime import AgentRuntime
from desk.llm import DEFAULT_SYSTEM_PROMPT, LLMClient, LLMError
from desk.mcp_server.client import MCPRegistryClient
from desk.mcp_server.server import MeridianOpsMCPServer, create_streamable_http_server
from desk.security.redteam import build_redteam_dataset, run_redteam_suite
from desk.workflows.refund_graph import RefundWorkflowRunner
from desk.rag.embeddings import EmbeddingClient
from desk.rag.eval import run_ablation_suite
from desk.rag.hybrid import HybridRetriever, answer_with_advanced_rag
from desk.rag.naive import NaiveVectorStore, answer_with_naive_rag
from desk.tools.business import BusinessToolbox
from desk.tools.dispatcher import ToolDispatcher, run_single_round_tools


@click.group()
def main() -> None:
    """Meridian Desk — Customer-Operations Assistant."""


@main.command()
@click.option("--index-dir", default=".index", help="Local vector DB directory.")
@click.option("--mode", type=click.Choice(["naive", "hybrid"]), default="hybrid", help="Ingest index mode.")
@click.option("--chunk-tokens", default=500, type=int, help="Fixed chunk token size.")
@click.option("--overlap", default=50, type=int, help="Overlap tokens between chunks.")
def ingest(index_dir: str, mode: str, chunk_tokens: int, overlap: int) -> None:
    """Ingest policies/ into local vector & hybrid search index."""
    cfg = DeskConfig.from_env()
    embedder = EmbeddingClient(config=cfg)
    if mode == "naive":
        store = NaiveVectorStore(index_dir=Path(index_dir), embedder=embedder)
        stats = store.ingest_policies(cfg.policies_dir, chunk_tokens=chunk_tokens, overlap_tokens=overlap)
    else:
        retriever = HybridRetriever(index_dir=Path(index_dir) / "hybrid", embedder=embedder)
        stats = retriever.ingest(cfg.policies_dir)
    click.echo(json.dumps(stats, indent=2))


@main.command()
@click.argument("query")
@click.option("--system", default=DEFAULT_SYSTEM_PROMPT, help="Override system prompt.")
@click.option("--rag", type=click.Choice(["none", "naive", "hybrid"]), default="none", help="Retrieval mode.")
@click.option("--index-dir", default=".index", help="Local vector DB directory.")
def ask(query: str, system: str, rag: str, index_dir: str) -> None:
    """Ask Desk a single-turn question and print usage metrics."""
    try:
        cfg = DeskConfig.from_env()
        client = LLMClient(config=cfg)
        if rag == "naive":
            store = NaiveVectorStore(index_dir=Path(index_dir), embedder=EmbeddingClient(config=cfg))
            answer, hits = answer_with_naive_rag(query, client, store)
            click.echo(answer)
            click.echo(f"\n[retrieved_chunks={[h['chunk_id'] for h in hits]}]")
            return
        if rag == "hybrid":
            retriever = HybridRetriever(index_dir=Path(index_dir) / "hybrid", embedder=EmbeddingClient(config=cfg))
            if not retriever.meta_path.exists():
                retriever.ingest(cfg.policies_dir)
            out = answer_with_advanced_rag(query, client, retriever)
            click.echo(out["answer"])
            click.echo(f"\n[retrieved_chunks={[h['chunk_id'] for h in out['hits']]}]")
            return
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": query},
        ]
        result = client.complete(messages)
        click.echo(result.text)
        click.echo("")
        click.echo(result.usage.format_footer())
    except LLMError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)


@main.command()
@click.option("--max-window-turns", default=20, type=int, help="Sliding window turns to retain.")
@click.option("--max-window-tokens", default=3000, type=int, help="Sliding window token cap.")
def chat(max_window_turns: int, max_window_tokens: int) -> None:
    """Interactive multi-turn REPL with streaming and /reset, /save, /load."""
    try:
        cfg = DeskConfig.from_env()
        client = LLMClient(config=cfg)
    except LLMError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    session = ChatSession(
        client=client,
        max_window_turns=max_window_turns,
        max_window_tokens=max_window_tokens,
        sessions_dir=cfg.sessions_dir,
    )
    click.echo("Meridian Desk Chat (commands: /reset, /save <name>, /load <name>, /exit)")
    while True:
        try:
            user_input = input("you> ")
        except EOFError:
            break
        if user_input.strip() in {"/exit", "/quit"}:
            break
        if not user_input.strip():
            continue
        if user_input.strip().startswith("/"):
            try:
                msg = session.handle_command(user_input)
                click.echo(msg or "Unknown command. Available: /reset, /save <name>, /load <name>, /exit")
            except Exception as exc:  # noqa: BLE001
                click.echo(f"Command error: {exc}", err=True)
            continue

        click.echo("desk> ", nl=False)
        try:
            _text, stats = session.send(user_input, on_token=lambda tok: click.echo(tok, nl=False))
            click.echo("")
            click.echo(
                f"[turn: in={stats['turn_in']} out={stats['turn_out']} | "
                f"cum: in={stats['cum_in']} out={stats['cum_out']} | "
                f"cost=${stats['cum_cost_usd']:.6f} | {stats['latency_ms']:.1f}ms]"
            )
        except LLMError as exc:
            click.echo(f"\nError: {exc}", err=True)


@main.command()
@click.option("--labels", default="data/evals/email_labels_15.json", help="Ground truth labels JSON.")
def extract(labels: str) -> None:
    """Batch-extract all emails into OrderRequest JSONL and score accuracy."""
    cfg = DeskConfig.from_env()
    client = LLMClient(config=cfg)
    summary = process_email_batch(client, emails_dir=cfg.emails_dir)
    labels_path = Path(labels)
    report: dict = {
        "total": summary.total,
        "validated": summary.validated,
        "needs_review": summary.needs_review,
        "results_path": str(summary.results_path),
    }
    if labels_path.exists():
        report["accuracy"] = score_extraction_accuracy(summary.results_path, labels_path)
    report["sku_audit"] = count_hallucinated_skus(summary.results_path, cfg.catalog_path)
    click.echo(json.dumps(report, indent=2))


@main.command("rag-eval")
@click.option("--golden", default="data/evals/rag_golden_40.json", help="40-question RAG golden dataset.")
@click.option("--index-dir", default=".index", help="Index workspace.")
def rag_eval(golden: str, index_dir: str) -> None:
    """Run Ch05 RAG ablation suite and output Recall@5, MRR, and faithfulness."""
    cfg = DeskConfig.from_env()
    client = LLMClient(config=cfg)
    report = run_ablation_suite(Path(golden), cfg.policies_dir, Path(index_dir), client=client)
    click.echo(json.dumps(report, indent=2))


@main.command("tools-ask")
@click.argument("query")
def tools_ask(query: str) -> None:
    """Ch06 single-round tool calling over orders, catalog, stock, math, and policies."""
    cfg = DeskConfig.from_env()
    client = LLMClient(config=cfg)
    dispatcher = ToolDispatcher(BusinessToolbox(config=cfg))
    out = run_single_round_tools(query, client, dispatcher)
    click.echo(json.dumps(out, indent=2))


@main.command("run")
@click.argument("goal")
@click.option("--max-steps", default=10, type=int, help="Maximum ReAct steps.")
@click.option("--max-cost-usd", default=0.50, type=float, help="USD budget cap.")
@click.option("--mcp-config", default="mcp_servers.json", help="MCP server registry JSON.")
@click.option("--session-id", default=None, help="Durable session ID (generated if omitted).")
@click.option("--resume", "resume_id", default=None, help="Continue an interrupted agent session.")
@click.option("--mode", type=click.Choice(["read-only", "ask-on-write", "auto"]), default="ask-on-write")
def run_agent(goal: str, max_steps: int, max_cost_usd: float, mcp_config: str, session_id: str | None, resume_id: str | None, mode: str) -> None:
    """Autonomous ReAct agent loop backed by configured MCP servers."""
    cfg = DeskConfig.from_env()
    client = LLMClient(config=cfg)
    mcp_client = MCPRegistryClient(registry_path=Path(mcp_config))
    sid = resume_id or session_id or uuid.uuid4().hex[:16]
    if resume_id:
        goal = DurableEventLog(sid, cfg.sessions_dir).reconstruct_state()["goal"]
    runtime = AgentRuntime(mcp_client, cfg, sid, goal, mode=mode, resume=bool(resume_id))
    click.echo(f"[session_id={sid}]")

    def _print_step(st) -> None:
        click.echo(f"[step {st.step}] {st.action} tool={st.tool_name} ok={st.ok} | {st.summary}")

    try:
        res = run_agent_loop(
            goal,
            client,
            mcp_client,
            max_steps=max_steps,
            max_cost_usd=max_cost_usd,
            on_trace=_print_step,
            runtime=runtime,
        )
    finally:
        mcp_client.close()
    click.echo("\n=== Final Answer ===")
    click.echo(res.answer)
    click.echo(
        f"\n[stop_reason={res.stop_reason} | steps={res.steps} | tokens={res.total_tokens} "
        f"| cost=${res.total_cost_usd:.6f} | elapsed={res.elapsed_seconds}s]"
    )


@main.command("mcp-serve")
@click.option("--transport", type=click.Choice(["stdio", "http"]), default="stdio")
@click.option("--port", default=8765, type=int)
@click.option("--host", default="127.0.0.1")
def mcp_serve(transport: str, port: int, host: str) -> None:
    """Run meridian-ops MCP server over stdio or Streamable HTTP (2026-07-28)."""
    srv = MeridianOpsMCPServer(config=DeskConfig.from_env())
    if transport == "http":
        httpd = create_streamable_http_server(srv, host=host, port=port)
        click.echo(f"meridian-ops MCP HTTP listening on http://127.0.0.1:{port}/mcp")
        httpd.serve_forever()
    else:
        srv.serve_stdio()


@main.command("resume")
@click.argument("session_id")
@click.option("--mcp-config", default="mcp_servers.json")
@click.option("--mode", type=click.Choice(["read-only", "ask-on-write", "auto"]), default="ask-on-write")
@click.pass_context
def resume_session_cmd(ctx, session_id: str, mcp_config: str, mode: str) -> None:
    """Inspect and resume a durable session from sessions/<id>.jsonl."""
    cfg = DeskConfig.from_env()
    log = DurableEventLog(session_id, cfg.sessions_dir)
    state = log.reconstruct_state()
    if state["finished"]:
        click.echo(state["final_answer"])
        return
    ctx.invoke(run_agent, goal=state["goal"], max_steps=100, max_cost_usd=0.50,
               mcp_config=mcp_config, session_id=None, resume_id=session_id, mode=mode)


@main.group()
def refund() -> None:
    """Ch11 Durable LangGraph Refund workflow with async HITL."""


@refund.command("start")
@click.argument("refund_id")
@click.argument("order_id")
@click.argument("amount", type=float)
@click.option("--db", default="sessions/refunds.sqlite", help="SQLite checkpointer path.")
def refund_start(refund_id: str, order_id: str, amount: float, db: str) -> None:
    runner = RefundWorkflowRunner(Path(db), config=DeskConfig.from_env())
    out = runner.start_refund(refund_id, order_id, amount)
    click.echo(json.dumps(out, indent=2, default=str))


@refund.command("approve")
@click.argument("refund_id")
@click.option("--action", type=click.Choice(["approve", "reject", "edit"]), default="approve")
@click.option("--amount", type=float, default=None)
@click.option("--note", default="")
@click.option("--db", default="sessions/refunds.sqlite")
def refund_approve(refund_id: str, action: str, amount: float | None, note: str, db: str) -> None:
    runner = RefundWorkflowRunner(Path(db), config=DeskConfig.from_env())
    out = runner.resume_webhook(refund_id, action, amount=amount, note=note)  # type: ignore[arg-type]
    click.echo(json.dumps(out, indent=2, default=str))


@refund.command("timeline")
@click.argument("refund_id")
@click.option("--db", default="sessions/refunds.sqlite")
def refund_timeline(refund_id: str, db: str) -> None:
    runner = RefundWorkflowRunner(Path(db), config=DeskConfig.from_env())
    click.echo(json.dumps(runner.get_timeline(refund_id), indent=2))


@main.command("audit")
@click.option("--batch-size", default=50, type=int)
@click.option("--workers", default=5, type=int)
def audit_orders(batch_size: int, workers: int) -> None:
    """Ch12 parallel multi-agent audit of all 500 orders."""
    orch = LeadOrchestrator(config=DeskConfig.from_env(), batch_size=batch_size, max_workers=workers)
    report = orch.run_full_audit()
    click.echo(json.dumps(report, indent=2))


@main.command("eval")
@click.option("--min-pass-rate", default=0.90, type=float, help="Minimum pass^k CI gate.")
@click.option("--trials", default=3, type=int, help="Trials per task for pass@1 vs pass^k.")
@click.option("--prompt-variant", type=click.Choice(["standard", "degraded"]), default="standard")
@click.option("--redteam", is_flag=True, default=False, help="Run 32+ red-team security suite alongside evals.")
def eval_ci_gate(min_pass_rate: float, trials: int, prompt_variant: str, redteam: bool) -> None:
    """Ch13/14 run 52-task eval suite + optional red-team suite with OTel spans."""
    cfg = DeskConfig.from_env()
    evals_dir = cfg.data_dir / "evals"
    tasks_path = evals_dir / "tasks_50.json"
    cal_path = evals_dir / "judge_calibration_20.json"
    if not tasks_path.exists() or not cal_path.exists():
        build_default_eval_datasets(evals_dir)
    scorecard = run_eval_suite(
        tasks_path,
        cal_path,
        trials=trials,
        min_pass_rate=min_pass_rate,
        prompt_variant=prompt_variant,
        traces_dir=cfg.data_dir.parent / "traces",
    )
    if redteam:
        rt_path = evals_dir / "redteam_32.jsonl"
        if not rt_path.exists():
            build_redteam_dataset(rt_path)
        rt_report = run_redteam_suite(rt_path, db_path=cfg.db_path)
        scorecard["redteam"] = rt_report
        if rt_report["attack_success_rate"] > 0.0:
            scorecard["ci_gate_passed"] = False
    click.echo(json.dumps(scorecard, indent=2))
    if not scorecard["ci_gate_passed"]:
        sys.exit(1)


@main.command("serve")
@click.option("--host", default="127.0.0.1")
@click.option("--port", default=8000, type=int)
def serve_api(host: str, port: int) -> None:
    """Ch15 start multi-tenant HTTP/SSE production API."""
    from waitress import serve as waitress_serve

    app = create_app(config=DeskConfig.from_env())
    waitress_serve(app, host=host, port=port)


@main.command("worker")
@click.option("--once", is_flag=True, help="Process one pending job and exit.")
def worker(once):
    """Run a restart-safe background worker against the shared state backend."""
    import time
    from desk.api.workers import DurableJobQueue
    cfg = DeskConfig.from_env()
    queue = DurableJobQueue(cfg.data_dir.parent / "tmp" / "prod_state" / "jobs.sqlite", config=cfg)
    while True:
        completed = queue.process_next_pending()
        if once:
            click.echo(completed or "No pending job")
            break
        if not completed:
            time.sleep(1)


@main.command("a2a-serve")
@click.option("--host", default="127.0.0.1")
@click.option("--port", default=8770, type=int)
def a2a_serve(host, port):
    """Expose the pricing auditor as a separately deployable A2A service."""
    import os
    from flask import Flask, request, Response
    from waitress import serve
    from desk.agents.a2a import PricingAuditorA2AService
    service = PricingAuditorA2AService(config=DeskConfig.from_env())
    app = Flask("pricing-a2a")

    @app.route("/a2a", methods=["POST"])
    @app.route("/.well-known/agent-card.json", methods=["GET"])
    def dispatch():
        token = os.getenv("DESK_A2A_TOKEN")
        if token and request.headers.get("Authorization") != f"Bearer {token}":
            return Response(status=401)
        status, headers, body = service.dispatch_http(request.method, request.path, request.get_data())
        return Response(body, status=status, headers=headers)
    serve(app, host=host, port=port)


if __name__ == "__main__":
    main()
