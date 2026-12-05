"""Brands on Indian shelves, from the Open Food Facts family of open databases (free, ODbL).

Open Food Facts, Open Beauty Facts, Open Products Facts and Open Pet Food Facts are crowd-sourced
catalogues of barcoded packaged products: anyone scans a pack and adds its brand, maker and category.
For each product in config/shelf.toml this collects every pack sold in India in the mapped
categories: barcode, pack name, brand(s), brand owner, quantity and labels. That gives the brands a
shopper sees on a shelf or a quick-commerce app, including small and new ones that never make the
news (Hocco, NIC, Go Zero, Hangyo in ice cream).

Coverage is what volunteers have scanned: strong for food, thinner for beauty and home care. The site
counts packs, not sales.

The search API allows about 10 requests a minute, so requests are 7 seconds apart. Each product is
refreshed every 30 days; a run stops after 40 minutes and the next run carries on.

  data/shelf/<product>.json   {"fetched_at", "packs": [{code, name, brands, owner, quantity, labels, db}]}

  python -m pipeline.run collect shelf
"""
from __future__ import annotations

import time
import tomllib
from datetime import datetime, timedelta, timezone

import requests

from .. import filestore
from ..config import DATA_DIR, ROOT

UA = "IndiaConsumerInsightsResearch/1.0 (https://sainiksharvesh-byte.github.io/vc-insights/; non-commercial, low volume)"
HOST = {"food": "world.openfoodfacts.org", "beauty": "world.openbeautyfacts.org",
        "products": "world.openproductsfacts.org", "petfood": "world.openpetfoodfacts.org"}
SITE = {"food": "Open Food Facts", "beauty": "Open Beauty Facts", "products": "Open Products Facts",
        "petfood": "Open Pet Food Facts"}
DELAY = 7.0
PAGE = 100
MAX_PAGES = 20
TIMEOUT = 45
REFRESH_DAYS = 30
BUDGET_S = 40 * 60
FIELDS = "code,product_name,product_name_en,brands,brand_owner,quantity,labels_tags,last_modified_t"


def _dir():
    return DATA_DIR / "shelf"


def load_map() -> dict[str, list[tuple[str, str]]]:
    """{product id: [(db, category tag)]} from config/shelf.toml."""
    raw = tomllib.loads((ROOT / "config" / "shelf.toml").read_text(encoding="utf-8"))
    return {pid: [tuple(x.split(":", 1)) for x in tags] for pid, tags in raw["shelf"].items()}


def load_all() -> dict[str, dict]:
    return {f.stem: filestore.read_json(f, {}) for f in sorted(_dir().glob("*.json"))}


def split_brands(s: str) -> list[str]:
    out = []
    for b in (s or "").split(","):
        b = " ".join(b.split()).strip(" .-")
        if not b or len(b) > 40 or len(b.split()) > 5 or "sold by" in b.lower() or b.lower() in ("na", "n/a", "none", "unknown", "generic"):
            continue
        out.append(b)
    return out


def _get(s, db, tag, page):
    field = "categories_tags_en"
    if tag.startswith("label="):          # e.g. "food:label=organic" searches by label, not category
        field, tag = "labels_tags_en", tag[len("label="):]
    params = {"countries_tags_en": "india", field: tag, "fields": FIELDS, "page_size": PAGE, "page": page}
    for attempt in range(2):
        r = s.get(f"https://{HOST[db]}/api/v2/search", params=params, timeout=TIMEOUT)
        time.sleep(DELAY)
        if r.status_code in (429, 502, 503, 504):
            time.sleep(30)
            continue
        r.raise_for_status()
        return r.json()
    r.raise_for_status()


def fetch_product(s, tags) -> tuple[list[dict], list[str]]:
    """(packs, tags that failed). A slow or failing tag is skipped, not fatal; it is retried next run."""
    packs, failed = {}, []
    for db, tag in tags:
        for page in range(1, MAX_PAGES + 1):
            try:
                d = _get(s, db, tag, page)
            except (requests.RequestException, ValueError):
                failed.append(f"{db}:{tag}")
                break
            for p in d.get("products", []):
                code = p.get("code")
                brands = split_brands(p.get("brands", ""))
                if not code or not brands:
                    continue
                packs[code] = {"code": code, "name": (p.get("product_name_en") or p.get("product_name") or "").strip()[:120],
                               "brands": brands, "owner": (p.get("brand_owner") or "").strip()[:80],
                               "quantity": (p.get("quantity") or "").strip()[:30],
                               "labels": [l.split(":", 1)[-1] for l in p.get("labels_tags", [])][:8], "db": db}
            if page * PAGE >= d.get("count", 0):
                break
    return list(packs.values()), failed


def run(conn=None, client=None, args=None) -> list[dict]:
    mapping = load_map()
    only = [p.strip() for p in (getattr(args, "products", None) or "").split(",") if p.strip()] if args else []
    have = load_all()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=REFRESH_DAYS)).isoformat()
    due = only or sorted((p for p in mapping if have.get(p, {}).get("fetched_at", "") < cutoff),
                         key=lambda p: have.get(p, {}).get("fetched_at", ""))
    s = requests.Session()
    s.headers["User-Agent"] = UA
    deadline = time.monotonic() + BUDGET_S
    done, packs, stopped, fails = 0, 0, None, 0
    for pid in due:
        if time.monotonic() > deadline:
            stopped = "time budget used; the next run carries on"
            break
        got, failed = fetch_product(s, mapping[pid])
        if failed and len(failed) == len(mapping[pid]):
            fails += 1
            print(f"  {pid:<24} no answer", flush=True)
            if fails >= 5:
                stopped = "the database stopped answering; the next run carries on"
                break
            continue
        fails = 0
        old = have.get(pid, {}).get("packs", []) if failed else []      # keep last month's packs for a failed tag
        merged = {p["code"]: p for p in old} | {p["code"]: p for p in got}
        filestore.write_json(_dir() / f"{pid}.json", {"fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                      "packs": list(merged.values()), "failed": failed})
        done, packs = done + 1, packs + len(got)
        print(f"  {pid:<24} {len(got):>5} packs", flush=True)
    out = {"products": done, "packs": packs, "due": len(due)}
    if stopped:
        out["stopped"] = stopped
    return [out]
