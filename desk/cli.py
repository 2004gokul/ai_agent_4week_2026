"""CLI entrypoint for Meridian Desk."""

from __future__ import annotations

import json
import sys
from pathlib import Path
import click

from desk.chat import ChatSession
from desk.config import DeskConfig
from desk.extract import count_hallucinated_skus, process_email_batch, score_extraction_accuracy
from desk.llm import DEFAULT_SYSTEM_PROMPT, LLMClient, LLMError


@click.group()
def main() -> None:
    """Meridian Desk — Customer-Operations Assistant."""


@main.command()
@click.argument("query")
@click.option("--system", default=DEFAULT_SYSTEM_PROMPT, help="Override system prompt.")
def ask(query: str, system: str) -> None:
    """Ask Desk a single-turn question and print usage metrics."""
    try:
        cfg = DeskConfig.from_env()
        client = LLMClient(config=cfg)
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


if __name__ == "__main__":
    main()
