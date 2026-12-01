"""CLI entrypoint for Meridian Desk."""

from __future__ import annotations

import sys
import click

from desk.chat import ChatSession
from desk.config import DeskConfig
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


if __name__ == "__main__":
    main()
