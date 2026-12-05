"""Momentum: is a product heating up or cooling down? Simple, checkable signals, no model.

- Reader interest: Wikipedia readers in the last 12 full months vs the 12 before. Wikipedia readership is
  falling overall (people get answers from search and AI), so each product is judged against the median
  change across all products: "+18 pts vs median" means it held up 18 points better than a typical product.
- Research: papers published in the last 3 full years vs the 3 before (OpenAlex counts of every match).
- Deals: funding, M&A and IPO headlines, and new entrants named, in the last 12 months.
- News: business headlines in the last 90 days vs the 90 before (only once tracking is old enough).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from statistics import median

NOW = datetime.now(timezone.utc)


def _months_back(n: int) -> list[str]:
    d = date.today().replace(day=1)
    out = []
    for _ in range(n):
        d = (d - timedelta(days=1)).replace(day=1)
        out.append(d.strftime("%Y-%m"))
    return out                                    # newest first, current month excluded


def interest_change(months: dict[str, int]) -> float | None:
    m = _months_back(24)
    last, prev = sum(months.get(x, 0) for x in m[:12]), sum(months.get(x, 0) for x in m[12:])
    if prev < 1200 or last == 0:                  # too few readers to say anything
        return None
    return (last / prev - 1) * 100


def research_change(years: dict) -> float | None:
    y = NOW.year - 1                              # last full year
    last = sum(int(years.get(str(k), 0)) for k in (y, y - 1, y - 2))
    prev = sum(int(years.get(str(k), 0)) for k in (y - 3, y - 4, y - 5))
    if prev < 5:
        return None
    return (last / prev - 1) * 100


def tracking_days(articles) -> int:
    first = min((a.get("first_seen", "") for a in articles if a.get("first_seen")), default="")
    if not first:
        return 0
    return (NOW - datetime.fromisoformat(first)).days


def compute(data, L) -> dict[str, dict]:
    """{topic: signals} for every topic, plus a heat score used to rank what is trending."""
    from .collectors.news import BUSINESS_EVENTS
    T = data.products
    tracked = tracking_days(data.articles.values())
    out = {}
    for t in T:
        iv = (data.interest.get(t) or {}).get("months", {})
        years = (data.topic_files.get(t) or {}).get("years", {})
        arts = L.articles.get(t, [])
        cut90, cut180 = (NOW - timedelta(days=90)).isoformat(), (NOW - timedelta(days=180)).isoformat()
        biz = [a for a in arts if a["event"] in BUSINESS_EVENTS]
        out[t] = {
            "interest": interest_change(iv),
            "interest_series": [(m, iv[m]) for m in sorted(iv)][-60:],
            "readers_12m": sum(iv.get(x, 0) for x in _months_back(12)),
            "article": (data.interest.get(t) or {}).get("article", ""),
            "interest_checked": t in data.interest,
            "research": research_change(years),
            "deals": len(L.deals(t)),
            "entrants": len(L.entrants(t)),
            "news_90": sum(1 for a in biz if a["published"] >= cut90),
            "news_prev_90": sum(1 for a in biz if cut180 <= a["published"] < cut90),
            "news_ok": tracked >= 180,
        }
    vals = [s["interest"] for s in out.values() if s["interest"] is not None]
    med = median(vals) if vals else 0.0
    for s in out.values():
        s["interest_median"] = med
        s["interest_rel"] = None if s["interest"] is None else s["interest"] - med
        s["label"] = label(s)
    # heat: rank-average of the signals that exist (products only), 0..100
    prods = [t for t in T if T[t]["kind"] == "product"]
    keys = [("interest_rel", 1.0), ("research", 0.5), ("deals", 1.0), ("entrants", 1.0), ("news_90", 0.5)]
    for k, w in keys:
        ranked = sorted((t for t in prods if out[t][k] is not None), key=lambda t: out[t][k])
        n = len(ranked)
        for i, t in enumerate(ranked):
            out[t].setdefault("_heat", []).append((w, i / max(n - 1, 1)))
    for t in prods:
        parts = out[t].pop("_heat", [])
        out[t]["heat"] = round(100 * sum(w * r for w, r in parts) / sum(w for w, _ in parts)) if parts else None
    return out


def label(s: dict) -> tuple[str, str]:
    """(word, colour) for the momentum badge."""
    r = s.get("interest_rel")
    hot = s["deals"] >= 3 or s["entrants"] >= 2
    if r is not None and r >= 10 or (hot and (r is None or r > -10)):
        return ("Rising", "green")
    if r is not None and r <= -10 and not hot:
        return ("Cooling", "orange")
    if r is None and not hot:
        return ("Early data", "gray")
    return ("Steady", "blue")
