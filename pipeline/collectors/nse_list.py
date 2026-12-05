"""Every company listed on the NSE main board and NSE Emerge (SME), from the exchange's public equity
lists (free CSV files in NSE's archives; one download each, no scraping).

Gives symbol, name, listing date and ISIN. The site uses it to mark companies as listed and to add
listed consumer and fintech companies the other sources missed (matched to a product by name, or to a
Wikidata record by ISIN).

  data/companies/nse.json   {ISIN: {symbol, name, listed, board}}

  python -m pipeline.run collect nse
"""
from __future__ import annotations

import csv
import io
from datetime import datetime

import requests

from .. import filestore
from ..config import DATA_DIR
from .companies_wd import UA

FILES = {"main": "https://archives.nseindia.com/content/equities/EQUITY_L.csv",
         "sme": "https://archives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv"}


def _date(s: str) -> str:
    for fmt in ("%d-%b-%Y", "%d-%b-%y", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s.strip(), fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def run(conn=None, client=None, args=None) -> list[dict]:
    out = {}
    for board, url in FILES.items():
        r = requests.get(url, headers={"User-Agent": UA}, timeout=60)
        r.raise_for_status()
        rows = csv.DictReader(io.StringIO(r.content.decode("utf-8-sig", "replace")))
        for row in rows:
            row = {k.strip().upper(): (v or "").strip() for k, v in row.items() if k}
            isin = row.get("ISIN NUMBER") or row.get("ISIN_NUMBER") or row.get("ISIN")
            if not isin:
                continue
            out[isin] = {"symbol": row.get("SYMBOL", ""), "name": row.get("NAME OF COMPANY", "") or row.get("NAME_OF_COMPANY", ""),
                         "listed": _date(row.get("DATE OF LISTING", "") or row.get("DATE_OF_LISTING", "")), "board": board}
    if out:
        filestore.write_json(DATA_DIR / "companies" / "nse.json", out)
    return [{"companies": len(out), "sme": sum(1 for v in out.values() if v["board"] == "sme")}]


def load() -> dict[str, dict]:
    return filestore.read_json(DATA_DIR / "companies" / "nse.json", {}) or {}
