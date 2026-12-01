"""CLI entrypoint for Meridian Desk."""

from __future__ import annotations

import sys
import click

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


if __name__ == "__main__":
    main()
