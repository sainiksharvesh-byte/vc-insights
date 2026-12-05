"""Results headlines: revenue, profit and loss of Indian companies, from Google News RSS (headlines only).

Private Indian companies file annual accounts with the Ministry of Corporate Affairs; startup outlets
read those filings and report them in headlines ("Licious' revenue rises 7% to Rs 728 Cr in FY25,
loss shrinks 40%"). Listed companies report quarterly results the same way. This collects such
headlines; pipeline/finparse.py reads the company, fiscal year and figures from each.

Searches:
- outlets that cover company filings (Entrackr, Inc42, YourStory, Moneycontrol, Economic Times, The
  Arc, VCCircle), month by month over the past two years once, then the past week on each run;
- every product: its terms plus revenue / profit / loss words, so small brands in a category are found.

A headline is kept only when finparse finds a figure or growth rate for a named metric. Only the
headline, outlet, date and link are stored; articles are not downloaded.

  data/financials/YYYY-MM.jsonl   {id, title, source, published, link, topics, query}
  data/financials/state.json      {query key: last run}

  python -m pipeline.run collect financials [--limit 60]
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import requests

from .. import filestore
from ..config import DATA_DIR, load_products
from ..finparse import parse
from ..products import mentions
from .news import UA, article_id, search, topic_terms

DELAY = 6.0
OUTLETS = ["entrackr.com", "inc42.com", "yourstory.com", "moneycontrol.com", "economictimes.indiatimes.com",
           "thearcweb.com", "vccircle.com", "the-ken.com"]
FIN = "(revenue OR loss OR profit OR EBITDA OR turnover)"
FY = "(FY26 OR FY25 OR FY24 OR FY27)"
BACKFILL_MONTHS = 24
PRODUCT_REFRESH_DAYS = 30


def _dir():
    return DATA_DIR / "financials"


def _month(d: str) -> str:
    return d[:7]


def save(items: list[dict]) -> int:
    by = {}
    for it in items:
        by.setdefault(_month(it["published"]), []).append(it)
    new = 0
    for m, its in by.items():
        path = _dir() / f"{m}.jsonl"
        cur = filestore.read_jsonl(path)
        for it in its:
            if it["id"] in cur:
                cur[it["id"]]["topics"] = sorted(set(cur[it["id"]].get("topics", [])) | set(it.get("topics", [])))
            else:
                cur[it["id"]] = it
                new += 1
        filestore.write_jsonl(path, cur)
    return new


def load_all() -> list[dict]:
    out = []
    for f in sorted(_dir().glob("*.jsonl")):
        out.extend(filestore.read_jsonl(f).values())
    return out


def _windows(months: int):
    """(after, before) for each half month back from today."""
    d = date.today().replace(day=1)
    for _ in range(months):
        start = d
        mid = d.replace(day=16)
        nxt = (d + timedelta(days=32)).replace(day=1)
        yield str(mid), str(nxt)
        yield str(start), str(mid)
        d = (d - timedelta(days=1)).replace(day=1)


def queries(state: dict, topics: dict) -> list[tuple[str, str, str | None]]:
    """[(state key, query, topic id or None)], most useful first."""
    today = datetime.now(timezone.utc).date().isoformat()
    week = (datetime.now(timezone.utc) - timedelta(days=6)).date().isoformat()
    out = []
    for site in OUTLETS:                     # this week's results headlines from each outlet
        k = f"week:{site}"
        if state.get(k, "")[:10] < week:
            out.append((k, f"site:{site} {FIN} {FY} when:7d", None))
    for after, before in _windows(BACKFILL_MONTHS):          # two-year backfill, once
        for site in OUTLETS:
            k = f"back:{site}:{after}"
            if k not in state and after < today:
                out.append((k, f"site:{site} {FIN} {FY} after:{after} before:{before}", None))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=PRODUCT_REFRESH_DAYS)).isoformat()
    due = sorted((t for t in topics if state.get(f"topic:{t}", "") < cutoff), key=lambda t: state.get(f"topic:{t}", ""))
    for t in due:
        window = "when:1y" if f"topic:{t}" not in state else "when:1m"
        out.append((f"topic:{t}", f"{topic_terms(topics[t])} India {FIN} (crore OR FY26 OR FY25) {window}", t))
    return out


def run(conn=None, client=None, args=None) -> list[dict]:
    topics = load_products()
    limit = (getattr(args, "limit", None) if args is not None else None) or 60
    state_path = _dir() / "state.json"
    state = filestore.read_json(state_path, {}) or {}
    s = requests.Session()
    s.headers["User-Agent"] = UA
    done = kept = new = 0
    stopped = None
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for key, q, tid in queries(state, topics)[:limit]:
        try:
            items = search(s, q)
        except RuntimeError as e:
            stopped = str(e)
            break
        except requests.RequestException as e:
            stopped = f"{e.__class__.__name__}; stopping for this round"
            break
        good = []
        for it in items:
            if not parse(it["title"]):
                continue
            tops = [tid] if tid and mentions(it["title"], tid) else []
            good.append({"id": article_id(it["title"], it["source"]), **it, "topics": tops, "query": key, "first_seen": now})
        new += save(good)
        kept += len(good)
        done += 1
        state[key] = now
        filestore.write_json(state_path, state)
        time.sleep(DELAY)
    out = {"searches": done, "results_headlines": kept, "new": new}
    if stopped:
        out["stopped"] = stopped
    return [out]
