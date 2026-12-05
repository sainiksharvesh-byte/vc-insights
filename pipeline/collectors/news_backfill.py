"""A deeper year of brand and company headlines for every product (Google News RSS, headlines only).

The daily news search returns at most ~100 headlines per search, so for a busy product the past year
is cut short and smaller brands never show up. This searches each product's business angle (brands,
launches, startups, funding, D2C) one quarter at a time for the past four quarters, plus a "new brand"
angle, so each product gets up to ~500 more headlines and the companies in them (named later by the
news-naming step, as for all headlines).

Runs in small rounds (Google refuses after ~80 quick searches); state is kept per product and window.

  data/news/backfill.json   {product id: [window keys done]}

  python -m pipeline.run collect news-backfill [--limit 60]
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import requests

from .. import filestore
from ..config import load_products
from ..products import mentions
from .news import BUSINESS, DELAY, UA, article_id, event_type, search, topic_terms

BRANDS = ("(brand OR brands OR D2C OR startup OR founders OR \"new brand\" OR launches OR \"homegrown\" "
          "OR \"bootstrapped\" OR \"Shark Tank\")")


def windows() -> list[tuple[str, str, str]]:
    """(key, angle, date filter): four quarters of the business angle, then a year of the brand angle."""
    out = []
    end = date.today()
    for q in range(4):
        start = end - timedelta(days=91)
        out.append((f"biz:{start.isoformat()[:7]}", BUSINESS, f"after:{start} before:{end}"))
        end = start
    out.append(("brands:1y", BRANDS, "when:1y"))
    return out


def run(conn=None, client=None, args=None) -> list[dict]:
    topics = load_products()
    limit = (getattr(args, "limit", None) if args is not None else None) or 60
    path = filestore.NEWS / "backfill.json"
    state = filestore.read_json(path, {}) or {}
    todo = [(tid, k, angle, win) for k, angle, win in windows() for tid in sorted(topics)
            if k not in state.get(tid, [])]
    todo.sort(key=lambda x: len(state.get(x[0], [])))          # products with the least backfill first
    s = requests.Session()
    s.headers["User-Agent"] = UA
    done = kept = new = 0
    stopped = None
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for tid, k, angle, win in todo[:limit]:
        try:
            items = search(s, f"{topic_terms(topics[tid])} India {angle} {win}")
        except RuntimeError as e:
            stopped = str(e)
            break
        except requests.RequestException as e:
            stopped = f"{e.__class__.__name__}; stopping for this round"
            break
        good = [{"id": article_id(it["title"], it["source"]), **it, "topics": [tid], "event": event_type(it["title"]),
                 "query": "business", "first_seen": now} for it in items if mentions(it["title"], tid)]
        n, _ = filestore.save_articles(good)
        new, kept, done = new + n, kept + len(good), done + 1
        state.setdefault(tid, []).append(k)
        filestore.write_json(path, state)
        time.sleep(DELAY)
    out = {"searches": done, "headlines": kept, "new": new, "left": len(todo) - done}
    if stopped:
        out["stopped"] = stopped
    return [out]
