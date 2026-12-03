"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env", override=False)


@dataclass(frozen=True)
class DeskConfig:
    api_key: str
    base_url: str | None
    model: str
    embed_model: str
    api_mode: str = "auto"
    price_input_per_1m: float = 0.15
    price_output_per_1m: float = 0.60
    data_dir: Path = ROOT_DIR / "data"
    db_path: Path = ROOT_DIR / "data" / "orders.db"
    catalog_path: Path = ROOT_DIR / "data" / "catalog.csv"
    policies_dir: Path = ROOT_DIR / "data" / "policies"
    emails_dir: Path = ROOT_DIR / "data" / "emails"
    sessions_dir: Path = ROOT_DIR / "sessions"
    outbox_dir: Path = ROOT_DIR / "outbox"
    mock_llm: bool = False
    embed_provider: str = "openai"
    embed_device: str = "cpu"

    @classmethod
    def from_env(cls) -> "DeskConfig":
        data_dir = Path(os.getenv("DESK_DATA_DIR", ROOT_DIR / "data"))
        embed_provider = os.getenv("DESK_EMBED_PROVIDER", "openai").strip().lower()
        return cls(
            api_key=os.getenv("OPENAI_API_KEY", ""),
            base_url=os.getenv("OPENAI_BASE_URL") or None,
            model=os.getenv("DESK_MODEL", os.getenv("OPENAI_MODEL", "gpt-4o-mini")),
            embed_model=os.getenv("DESK_EMBED_MODEL", "nomic-ai/nomic-embed-text-v1.5" if embed_provider == "nomic" else "text-embedding-3-small"),
            embed_provider=embed_provider,
            embed_device=os.getenv("DESK_EMBED_DEVICE", "cpu"),
            api_mode=os.getenv("DESK_API_MODE", "auto").strip().lower(),
            price_input_per_1m=float(os.getenv("DESK_PRICE_INPUT_PER_1M", "0.15")),
            price_output_per_1m=float(os.getenv("DESK_PRICE_OUTPUT_PER_1M", "0.60")),
            data_dir=data_dir,
            db_path=Path(os.getenv("DESK_DB_PATH", data_dir / "orders.db")),
            catalog_path=Path(os.getenv("DESK_CATALOG_PATH", data_dir / "catalog.csv")),
            policies_dir=Path(os.getenv("DESK_POLICIES_DIR", data_dir / "policies")),
            emails_dir=Path(os.getenv("DESK_EMAILS_DIR", data_dir / "emails")),
            sessions_dir=Path(os.getenv("DESK_SESSIONS_DIR", ROOT_DIR / "sessions")),
            outbox_dir=Path(os.getenv("DESK_OUTBOX_DIR", ROOT_DIR / "outbox")),
            mock_llm=os.getenv("DESK_MOCK_LLM", "0") == "1",
        )
