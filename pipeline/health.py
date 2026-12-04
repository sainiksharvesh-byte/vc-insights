"""Is everything still running? A daily check of every source, shown on the website's Status page.

  python -m pipeline.health        # prints the report; exit code 1 if something needs attention
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

from . import filestore
from .config import DB_PATH, load_products


def report() -> dict:
    now = datetime.now(timezone.utc)
    iso = lambda d: (now - timedelta(days=d)).isoformat()
    T = load_products()
    topics = filestore.load_topics()
    state = filestore.read_json(filestore.NEWS / "state.json", {})
    months = sorted({(now - timedelta(days=d)).strftime("%Y-%m") for d in (0, 31)})
    recent = [a for a in filestore.load_articles(months).values()]
    names = filestore.load_names()
    from .collectors.news import event_type
    from .extract.news_names import NAMED_EVENTS
    backlog = sum(1 for a in filestore.load_articles().values()
                  if a["id"] not in names and event_type(a["title"]) in NAMED_EVENTS)

    checks = []

    def add(name, ok, detail, severe=False):
        checks.append({"check": name, "ok": bool(ok), "detail": detail, "severe": severe and not ok})

    never_papers = [t for t in T if t not in topics]
    stale_papers = [t for t in T if t in topics and topics[t].get("fetched_at", "") < iso(45)]
    add("Research papers searched for every topic", not never_papers,
        f"{len(T) - len(never_papers)} of {len(T)} topics searched; {len(never_papers)} waiting"
        + (" (the free OpenAlex budget covers about 30 topics a day; an API key removes the wait)" if never_papers else ""))
    add("Paper searches up to date (within 45 days)", not stale_papers, f"{len(stale_papers)} topics out of date")
    news_missing = [t for t in T if state.get(t, "") < iso(3)]
    add("News searched for every topic in the last 3 days", len(news_missing) < len(T) * 0.1,
        f"{len(T) - len(news_missing)} of {len(T)} topics", severe=len(news_missing) > len(T) * 0.5)
    last2 = sum(1 for a in recent if a.get("first_seen", "") >= iso(2))
    add("New headlines in the last 2 days", last2 > 0, f"{last2:,} new headlines", severe=True)
    add("Business headlines named by the model", backlog < 2000, f"{backlog:,} waiting for the daily model run")

    try:
        c = sqlite3.connect(DB_PATH)
        runs = c.execute("SELECT source_id, MAX(started_at), ok FROM runs GROUP BY source_id").fetchall()
        for src, started, ok in runs:
            # data.gov.in refuses GitHub's servers, so UPI is collected by hand on a laptop now and then.
            days = 40 if src.startswith("datagovin") else 3
            fresh = started and started >= iso(days)
            add(f"Collector '{src}' ran in the last {days} days and succeeded", fresh and (ok or days > 3),
                f"last run {started[:16] if started else 'never'}, {'ok' if ok else 'failed'}")
        docs = c.execute("SELECT COUNT(*) FROM documents WHERE source_id='sebi_drhp'").fetchone()[0]
        add("IPO filings tracked", docs > 0, f"{docs:,} filings")
    except sqlite3.Error as e:
        add("Database readable", False, str(e), severe=True)

    return {"at": now.isoformat(timespec="seconds"), "checks": checks,
            "ok": all(c["ok"] for c in checks), "severe": any(c["severe"] for c in checks)}


def main() -> int:
    r = report()
    for c in r["checks"]:
        print(f"{'OK  ' if c['ok'] else 'WARN'}  {c['check']}: {c['detail']}")
    print(json.dumps({"ok": r["ok"], "severe": r["severe"]}))
    return 1 if r["severe"] else 0


if __name__ == "__main__":
    sys.exit(main())
