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
    price_input_per_1m: float
    price_output_per_1m: float
    data_dir: Path
    db_path: Path
    catalog_path: Path
    policies_dir: Path
    emails_dir: Path
    sessions_dir: Path
    outbox_dir: Path
    mock_llm: bool

    @classmethod
    def from_env(cls) -> "DeskConfig":
        data_dir = Path(os.getenv("DESK_DATA_DIR", ROOT_DIR / "data"))
        return cls(
            api_key=os.getenv("OPENAI_API_KEY", ""),
            base_url=os.getenv("OPENAI_BASE_URL") or None,
            model=os.getenv("DESK_MODEL", os.getenv("OPENAI_MODEL", "gpt-4o-mini")),
            embed_model=os.getenv("DESK_EMBED_MODEL", "text-embedding-3-small"),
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
