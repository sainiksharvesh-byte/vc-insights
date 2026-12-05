"""Reader interest per product: monthly views of its English Wikipedia article (official Wikimedia API).

Google Trends would be the natural source for search interest, but it refuses scripts (HTTP 429 on the
first request), and blocks are never worked around. Wikipedia pageviews are an official, free stand-in:
how many people read about "Shampoo" or "Unified Payments Interface" each month since 2016.
They are global readers of the English article, not Indian searches; the website says so.

For each topic the article is found once with Wikipedia's search and kept only if its title names the
topic (or set by hand with `wiki = "Title"` in config/taxonomy.toml). Views refresh every 25 days.

  data/interest/<topic>.json   {"article", "months": {"2026-10": 5838, ...}, "fetched_at"}
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

import requests

from .. import filestore
from ..config import load_products
from ..products import mentions

API = "https://en.wikipedia.org/w/api.php"
VIEWS = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/"
         "{title}/monthly/2016010100/{end}00")
# Wikimedia's user-agent policy asks scripts for a contact; the project's public site is it (approved by the owner).
UA = "IndiaConsumerInsightsResearch/1.0 (https://sainiksharvesh-byte.github.io/vc-insights/; non-commercial, low volume)"
REFRESH_DAYS = 25
DELAY = 1.0


def _dir():
    from ..config import DATA_DIR
    return DATA_DIR / "interest"


def candidates(topic: dict) -> list[str]:
    """Exact article titles to try, in order: the topic's name, then its terms (singular, capitalised)."""
    out = []
    for t in [topic["name"], *topic["terms"]]:
        t = t.strip()
        if not t or "," in t:
            continue
        t = t[0].upper() + t[1:]
        if t not in out:
            out.append(t)
    return out[:6]


def _get(session, url, **kw):
    """GET; on 429 wait as asked (at most 2 minutes) and try once more, then give up for today."""
    r = session.get(url, timeout=30, **kw)
    if r.status_code == 429:
        time.sleep(min(int(r.headers.get("retry-after", "60") or 60), 120))
        r = session.get(url, timeout=30, **kw)
    return r


def resolve(session, titles: list[str]) -> dict[str, str]:
    """{asked title: article title} for titles that exist (after redirects) and are not disambiguation pages."""
    found = {}
    for i in range(0, len(titles), 20):
        chunk = titles[i:i + 20]
        r = _get(session, API, params={"action": "query", "format": "json", "redirects": 1, "titles": "|".join(chunk),
                                       "prop": "pageprops", "ppprop": "disambiguation"})
        r.raise_for_status()
        q = r.json().get("query") or {}
        step = {x["from"]: x["to"] for x in q.get("normalized", [])}
        # a redirect to a section ("Air fryer" -> "Convection oven#Air fryer") would count the whole bigger article
        redir = {x["from"]: (x["to"] if not x.get("tofragment") else None) for x in q.get("redirects", [])}
        ok = {p["title"] for p in q.get("pages", {}).values()
              if "missing" not in p and "invalid" not in p and "disambiguation" not in (p.get("pageprops") or {})}
        for t in chunk:
            final = redir.get(step.get(t, t), step.get(t, t))
            if final in ok:
                found[t] = final
        time.sleep(DELAY)
    return found


def find_articles(session, topics: dict[str, dict]) -> dict[str, str]:
    # a hand-set `wiki` title is the only candidate ("" = no fair match); it still goes through redirects
    asked = {tid: ([t["wiki"]] if t["wiki"] else []) if t.get("wiki") is not None else candidates(t)
             for tid, t in topics.items()}
    found = resolve(session, sorted({c for cs in asked.values() for c in cs}))
    return {tid: next((found[c] for c in cs if c in found), "") for tid, cs in asked.items()}


def fetch_views(session, title: str) -> dict[str, int]:
    last = (date.today().replace(day=1) - timedelta(days=1)).replace(day=1)       # last full month
    end = (last.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    r = _get(session, VIEWS.format(title=quote(title.replace(" ", "_"), safe=""), end=end.strftime("%Y%m%d")))
    if r.status_code == 404:
        return {}
    r.raise_for_status()
    return {f"{it['timestamp'][:4]}-{it['timestamp'][4:6]}": it["views"] for it in r.json().get("items", [])}


def load_all() -> dict[str, dict]:
    d = _dir()
    return {f.stem: filestore.read_json(f, {}) for f in d.glob("*.json")} if d.exists() else {}


def run(conn=None, client=None, args=None) -> list[dict]:
    topics = load_products()
    only = [p.strip() for p in (getattr(args, "products", None) or "").split(",") if p.strip()] if args else []
    limit = getattr(args, "limit", None) if args is not None else None
    have = load_all()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=REFRESH_DAYS)).isoformat()
    due = only or [t for t in topics if have.get(t, {}).get("fetched_at", "") < cutoff]
    s = requests.Session()
    s.headers["User-Agent"] = UA
    due = due[: limit or None]
    done = matched = 0
    stopped = None
    try:
        articles = find_articles(s, {t: topics[t] for t in due})
    except requests.HTTPError as e:
        return [{"topics": 0, "stopped": f"Wikipedia refused the title lookup ({e}); stopping for today"}]
    for tid in due:
        try:
            title = articles.get(tid, "")
            months = fetch_views(s, title) if title else {}
            time.sleep(DELAY)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code in (403, 429):
                stopped = f"Wikimedia refused (HTTP {e.response.status_code}); stopping for today"
                break
            print(f"  {tid}: {e}", flush=True)
            continue
        filestore.write_json(_dir() / f"{tid}.json", {"id": tid, "article": title, "months": months,
                                                       "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        done += 1
        matched += bool(months)
        print(f"  {tid:<24} {title or '(no article)':<40} {sum(months.values()):>12,} views", flush=True)
    out = {"topics": done, "with_article": matched}
    if stopped:
        out["stopped"] = stopped
    return [out]
