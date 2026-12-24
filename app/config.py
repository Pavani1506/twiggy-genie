"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DEFAULT_DATABASE_URL = "sqlite:///./twiggy_genie.db"
DEFAULT_DATA_DIR = "data"


def normalize_database_url(url: str) -> str:
    """Normalize PostgreSQL URLs to use the installed psycopg v3 driver."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


@dataclass(frozen=True)
class Settings:
    """Runtime settings for the Twiggy Genie API and seed scripts."""

    app_name: str
    app_version: str
    database_url: str
    data_dir: Path
    archive_path: Path | None
    auto_init_db: bool


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load and cache settings from process environment."""
    raw_db_url = os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL).strip()
    raw_data_dir = os.getenv("TWIGGY_DATA_DIR", DEFAULT_DATA_DIR).strip()
    raw_archive = os.getenv("TWIGGY_ARCHIVE", "").strip()
    auto_init_raw = os.getenv("TWIGGY_AUTO_INIT_DB", "true").strip().lower()

    return Settings(
        app_name=os.getenv("TWIGGY_APP_NAME", "Twiggy Genie API").strip(),
        app_version=os.getenv("TWIGGY_APP_VERSION", "0.1.0").strip(),
        database_url=normalize_database_url(raw_db_url),
        data_dir=Path(raw_data_dir),
        archive_path=Path(raw_archive) if raw_archive else None,
        auto_init_db=auto_init_raw not in {"0", "false", "no", "off"},
    )
