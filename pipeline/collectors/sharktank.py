"""Shark Tank India pitches, from the Wikipedia season pages (free, official MediaWiki API, CC BY-SA).

Each season page has a table of every pitch: brand, idea, city, original ask, deal and the sharks who
invested. That is a list of several hundred young Indian consumer brands with a stated ask, so an
implied valuation (ask amount / equity offered), and a deal where one was struck.

  data/companies/sharktank.json   {"pitches": [{season, brand, idea, city, ask, deal, sharks, ask_cr, ask_pct,
                                    ask_val_cr, deal_cr, deal_pct, deal_val_cr}],
                                    "updates": [{season, brand, idea, before, after, previous}]}

  python -m pipeline.run collect sharktank
"""
from __future__ import annotations

import html
import re
import time

import requests

from .. import filestore
from ..config import DATA_DIR
from .companies_wd import UA

API = "https://en.wikipedia.org/w/api.php"
TERMS = re.compile(r"₹?\s*(\d[\d,.]*)\s*(lakhs?|lacs?|crores?|cr|k|thousand)?\s*for\s*(\d+(?:\.\d+)?)\s*%", re.I)
CELL = re.compile(r"<t([hd])([^>]*)>(.*?)</t[hd]>", re.S)


def _text(h: str) -> str:
    h = re.sub(r"<style.*?</style>|<sup.*?</sup>", "", h, flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", h)).split())


def money_terms(s: str) -> tuple[float | None, float | None, float | None]:
    """'₹50 lakhs for 5% equity' -> (0.5 crore, 5.0 %, 10.0 crore implied valuation)."""
    m = TERMS.search(s or "")
    if not m:
        return None, None, None
    v = float(m.group(1).replace(",", ""))
    u = (m.group(2) or "").lower()
    cr = v / 100 if u.startswith(("lakh", "lac")) else v if u.startswith("cr") else v / 1e4 if u in ("k", "thousand") else v / 1e7
    if not u and v < 1000:          # "1 for 2.5%" style rows mean crore
        cr = v
    pct = float(m.group(3))
    return round(cr, 3), pct, (round(cr * 100 / pct, 2) if pct else None)


def grid(table_html: str) -> list[list[tuple[str, str]]]:
    """Expand a wikitable into rows of (cell kind h/d, text), honouring rowspan and colspan."""
    rows = re.findall(r"<tr.*?</tr>", table_html, re.S)
    out, pending = [], {}                    # pending[(row, col)] = cell carried down by rowspan
    for ri, r in enumerate(rows):
        line, ci = [], 0
        cells = CELL.findall(r)
        k = 0
        while k < len(cells) or (ri, ci) in pending:
            if (ri, ci) in pending:
                line.append(pending.pop((ri, ci)))
                ci += 1
                continue
            kind, attrs, body = cells[k]
            k += 1
            rs = int((re.search(r'rowspan="(\d+)"', attrs) or [0, 1])[1])
            cs = int((re.search(r'colspan="(\d+)"', attrs) or [0, 1])[1])
            cell = (kind, _text(body))
            for c in range(cs):
                line.append(cell)
                for d in range(1, rs):
                    pending[(ri + d, ci + c)] = cell
            ci += cs
        out.append(line)
    return out


def parse_season(page_html: str, season: str) -> tuple[list[dict], list[dict]]:
    """(pitches, follow-ups): follow-ups are the 'pre/post Shark Tank status' tables of returning brands."""
    pitches, updates = [], []
    for tb in re.findall(r'<table class="wikitable.*?</table>', page_html, re.S):
        g = grid(tb)
        if len(g) < 2:
            continue
        head = [t.lower() for _, t in g[0]]
        col = lambda *names: next((i for i, h in enumerate(head) if any(n in h for n in names)), None)
        b, idea = col("brand"), col("idea", "description", "product")
        if b is None:
            continue
        ask, deal, city = col("original ask", "ask"), col("deal"), col("city", "location")
        if ask is not None:
            inv = col("invest")
            body = g[2:] if inv is not None and all(k == "h" for k, _ in g[1]) else g[1:]
            sharks = {i: t for i, (k, t) in enumerate(g[1]) if k == "h" and inv is not None and i >= inv} if body is not g[1:] else {}
            for r in body:
                cell = lambda i: r[i][1] if i is not None and i < len(r) else ""
                brand = cell(b)
                if not brand or len(brand) > 60 or not TERMS.search(cell(ask)):
                    continue
                a_cr, a_pct, a_val = money_terms(cell(ask))
                d_cr, d_pct, d_val = money_terms(cell(deal))
                who = [n for i, n in sharks.items() if cell(i).strip().upper().startswith("Y")]
                pitches.append({"season": season, "brand": brand, "idea": cell(idea), "city": cell(city), "ask": cell(ask),
                                "deal": cell(deal), "sharks": who, "ask_cr": a_cr, "ask_pct": a_pct, "ask_val_cr": a_val,
                                "deal_cr": d_cr, "deal_pct": d_pct, "deal_val_cr": d_val})
        else:
            pre, post = col("pre shark", "before"), col("post shark", "after")
            if pre is None or post is None:
                continue
            for r in g[1:]:
                cell = lambda i: r[i][1] if i is not None and i < len(r) else ""
                if cell(b):
                    updates.append({"season": season, "brand": cell(b), "idea": cell(idea), "before": cell(pre), "after": cell(post),
                                    "previous": cell(col("previous"))})
    return pitches, updates


def run(conn=None, client=None, args=None) -> list[dict]:
    s = requests.Session()
    s.headers["User-Agent"] = UA
    d = s.get(API, params={"action": "query", "list": "search", "srsearch": 'intitle:"Shark Tank India season"',
                           "srlimit": 20, "format": "json"}, timeout=60).json()
    pages = sorted(x["title"] for x in d["query"]["search"] if re.fullmatch(r"Shark Tank India season \d+", x["title"]))
    out, updates = [], []
    for title in pages:
        time.sleep(1)
        p = s.get(API, params={"action": "parse", "page": title, "prop": "text", "format": "json", "formatversion": 2},
                  timeout=60).json()
        rows, ups = parse_season(p["parse"]["text"], title.rsplit(" ", 1)[-1])
        out += rows
        updates += ups
        print(f"  {title}: {len(rows)} pitches, {len(ups)} follow-ups", flush=True)
    if out:
        filestore.write_json(DATA_DIR / "companies" / "sharktank.json", {"pitches": out, "updates": updates})
    return [{"seasons": len(pages), "pitches": len(out), "follow_ups": len(updates)}]


def load() -> dict:
    d = filestore.read_json(DATA_DIR / "companies" / "sharktank.json", {}) or {}
    return d if isinstance(d, dict) else {"pitches": d, "updates": []}
