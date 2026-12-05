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


def load_products() -> dict[str, dict]:
    """Every topic of config/taxonomy.toml, categories first then their products:
    {id: {"name", "industry", "kind": "category"|"product", "category", "terms", "search"?,
          "news"?, "wiki"?, "alt": [...], "products": [...] (categories only)}}."""
    with open(CONFIG_DIR / "taxonomy.toml", "rb") as f:
        cats = tomllib.load(f)["categories"]
    out: dict[str, dict] = {}
    for cid, c in cats.items():
        out[cid] = {"name": c["name"], "industry": c["industry"], "kind": "category", "category": cid,
                    "terms": c["terms"], "alt": c.get("alt", []),
                    "products": [p["id"] for p in c.get("products", [])],
                    **({"search": c["search"]} if c.get("search") else {}),
                    **({"news": c["news"]} if c.get("news") else {}),
                    **({"wiki": c["wiki"]} if "wiki" in c else {})}
    for cid, c in cats.items():
        for p in c.get("products", []):
            if p["id"] in out:
                raise ValueError(f"taxonomy: duplicate id {p['id']}")
            out[p["id"]] = {"name": p["name"], "industry": c["industry"], "kind": "product", "category": cid,
                            "terms": p["terms"], "alt": p.get("alt", []),
                            **({"search": p["search"]} if p.get("search") else {}),
                            **({"news": p["news"]} if p.get("news") else {}),
                            **({"wiki": p["wiki"]} if "wiki" in p else {})}
    return out


def load_theories() -> dict[str, dict]:
    """{theory_id: {"name", "group", "idea", "so_what", "patterns"}} from config/theories.toml."""
    with open(CONFIG_DIR / "theories.toml", "rb") as f:
        return tomllib.load(f)["theories"]


def get_source(source_id: str) -> dict:
    for s in load_sources():
        if s["id"] == source_id:
            return s
    raise KeyError(f"No source '{source_id}' in config/sources.toml")
