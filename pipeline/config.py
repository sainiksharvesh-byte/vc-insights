"""Paths and config loading."""
from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
INBOX_DIR = DATA_DIR / "inbox"
DB_PATH = DATA_DIR / "insights.db"


def load_settings() -> dict:
    with open(CONFIG_DIR / "settings.toml", "rb") as f:
        return tomllib.load(f)


def load_sources() -> list[dict]:
    with open(CONFIG_DIR / "sources.toml", "rb") as f:
        return tomllib.load(f)["source"]


def load_industries() -> dict[str, dict]:
    """{industry_id: {"name": ..., "sector": ...}} from config/industries.toml."""
    with open(CONFIG_DIR / "industries.toml", "rb") as f:
        return tomllib.load(f)["industries"]


def get_source(source_id: str) -> dict:
    for s in load_sources():
        if s["id"] == source_id:
            return s
    raise KeyError(f"No source '{source_id}' in config/sources.toml")
