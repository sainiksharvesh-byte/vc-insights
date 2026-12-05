"""Research papers found through the theories, from OpenAlex (free scholarly index).

The product search (papers.py) finds studies of one product. This finds Indian consumer studies by the
theory they apply, which brings in research that names no single product (UPI trust, impulse buying in
quick commerce, financial literacy of women investors...). For each theory in config/theories.toml:

1. Founding paper: the `seminal` title is looked up once (title search, publication year +-1, title
   words must match closely). It is linked only when found, with its citation count.
2. Indian studies:  ("phrase" OR ...) AND (India OR Indian) AND (consumer words)
   A paper is kept only if its own abstract names the theory (the theory's patterns), names India,
   and talks about people (consumers, users, investors...) at least twice. Abstract findings are
   sentences copied from the abstract, as for product papers.

Papers go into the same store as product papers; at site-build time a paper that passes a product's
relevance rule is also shown on that product's page.

  data/research/theories/<theory>.json   {"papers": [ids], "scores", "found", "years", "seminal", "fetched_at", "full_at"}

Budget and refresh as papers.py: new papers monthly, full search every 6 months, oldest first; a run
stopped by the OpenAlex daily budget carries on the next day.
"""
from __future__ import annotations

import math
import re
import time
from datetime import datetime, timedelta, timezone

import requests

from .. import db, filestore
from ..config import load_theories
from ..products import theory_patterns
from .papers import (INDIA_PALE_ALE, PEOPLE, PER_PAGE, SELECT, UA, BudgetExhausted, _get, _norm_title, _params,
                     to_paper)

MAX_PAGES = 3
MIN_KEEP_PER_PAGE = 3
REFRESH_DAYS = 30
FULL_REFRESH_DAYS = 180
PEOPLE_WORDS = ("(consumer OR consumers OR customer OR customers OR users OR buyers OR shoppers OR investors "
                "OR purchase OR households OR respondents)")


def _dir():
    return filestore.RESEARCH / "theories"


def theory_file(tid: str):
    return _dir() / f"{tid}.json"


def load_all() -> dict[str, dict]:
    d = _dir()
    return {f.stem: filestore.read_json(f, {}) for f in sorted(d.glob("*.json"))} if d.exists() else {}


def query(theory: dict) -> str:
    ors = " OR ".join(f'"{s}"' if (" " in s or "-" in s) else s for s in theory["search"])
    return f"({ors}) AND (India OR Indian) AND {PEOPLE_WORDS}"


def relevant(title: str, abstract: str, tid: str) -> bool:
    text = INDIA_PALE_ALE.sub("", title + " " + abstract)
    if not any(p.search(text) for p in theory_patterns()[tid]):
        return False
    return bool(re.search(r"\bIndia", text)) and len(PEOPLE.findall(text)) >= 2


def _words(t: str) -> set[str]:
    return set(_norm_title(t).split())


def find_seminal(session, title: str, year: int) -> dict | None:
    """The founding paper in OpenAlex, only on a close title match within a year of the cited year."""
    words = re.sub(r"[^\w\s'-]", " ", title)
    params = {"filter": f"title.search:{words},publication_year:{year - 1}-{year + 1}", "sort": "cited_by_count:desc",
              "per-page": 5, "select": "id,doi,display_name,publication_year,cited_by_count,primary_location,authorships"}
    params.update({k: v for k, v in _params("x").items() if k == "api_key"})
    want = _words(title)
    for w in _get(session, params).get("results", []):
        got = _words(w.get("display_name") or "")
        if got and len(want & got) / len(want | got) >= 0.75:
            loc = w.get("primary_location") or {}
            return {"id": w["id"].rsplit("/", 1)[-1], "doi": w.get("doi"), "title": w.get("display_name"),
                    "year": w.get("publication_year"), "cited_by": w.get("cited_by_count") or 0,
                    "venue": (loc.get("source") or {}).get("display_name"),
                    "authors": [a["author"]["display_name"] for a in (w.get("authorships") or [])[:4] if a.get("author")]}
    return None


def fetch_theory(session, tid: str, theory: dict, since: str | None) -> dict:
    q = query(theory)
    extra = f",from_created_date:{since[:10]}" if since else ""
    found, kept, seen, first_top = 0, [], set(), 1
    for page in range(MAX_PAGES):
        data = _get(session, {**_params(q, extra), "sort": "relevance_score:desc", "per-page": PER_PAGE,
                              "select": SELECT, "page": page + 1})
        found = data.get("meta", {}).get("count", 0)
        results = data.get("results", [])
        top = max((w.get("relevance_score") or 0 for w in results), default=1) or 1
        if page == 0:
            first_top = top
        n_page = 0
        for w in results:
            p = to_paper(w)
            key = _norm_title(p["title"])
            if not p["title"] or key in seen or len(p["abstract"]) < 200 or not relevant(p["title"], p["abstract"], tid):
                continue
            seen.add(key)
            p["_score"] = round((w.get("relevance_score") or 0) / first_top + 0.15 * math.log10(1 + p["cited_by"])
                                + 0.3 * bool(re.search(r"\bIndia", INDIA_PALE_ALE.sub("", p["title"]))), 4)
            kept.append(p)
            n_page += 1
        # numbered pages: OpenAlex refuses cursor paging (HTTP 401) on later pages without a key
        if len(results) < PER_PAGE or n_page < MIN_KEEP_PER_PAGE:
            break
    years = {}
    if not since:
        g = _get(session, {**_params(q), "group_by": "publication_year"})
        years = {str(x["key"]): x["count"] for x in g.get("group_by", []) if str(x["key"]).isdigit()}
    return {"query": q, "found": found, "papers": kept, "years": years}


def due(only=None) -> list[tuple[str, bool]]:
    T = load_theories()
    have, now = load_all(), datetime.now(timezone.utc)
    out = []
    for t, v in T.items():
        if not v.get("search"):
            continue
        s = have.get(t) or {}
        full = s.get("full_at", "") < (now - timedelta(days=FULL_REFRESH_DAYS)).isoformat()
        if full or s.get("fetched_at", "") < (now - timedelta(days=REFRESH_DAYS)).isoformat():
            out.append((t, full, s.get("full_at", ""), s.get("fetched_at", "")))
    out.sort(key=lambda x: (bool(x[2]), x[2] if x[1] else "9", x[3]))
    if only:                                   # asked for by name: due ones as due, the rest in full
        d = {t: f for t, f, _, _ in out}
        return [(t, d.get(t, True)) for t in only if t in T]
    return [(t, f) for t, f, _, _ in out]


def shards(n: int = 12) -> list[str]:
    """Due theories split into at most n comma-joined lists, one per GitHub job (each job has its own budget)."""
    ids = [t for t, _ in due()]
    k = max(1, min(n, len(ids)))
    return [",".join(ids[i::k]) for i in range(k)] if ids else []


def run(conn=None, client=None, args=None) -> list[dict]:
    only = [p.strip() for p in (getattr(args, "products", None) or "").split(",") if p.strip()] if args else []
    limit = getattr(args, "limit", None) if args is not None else None
    T = load_theories()
    s = requests.Session()
    s.headers["User-Agent"] = UA
    s.budget_low = False                        # type: ignore[attr-defined]
    done, n_papers, n_seminal, stopped = 0, 0, 0, None
    for tid, full in due(only)[: limit or None]:
        old = filestore.read_json(theory_file(tid), {}) or {}
        try:
            seminal, checked = old.get("seminal"), old.get("seminal_checked", False)
            if T[tid].get("seminal") and not checked:
                seminal = find_seminal(s, T[tid]["seminal"]["title"], T[tid]["seminal"]["year"])
                checked = True
            res = fetch_theory(s, tid, T[tid], None if full else old.get("fetched_at"))
        except BudgetExhausted as e:
            stopped = str(e)
            break
        except requests.HTTPError as e:
            print(f"  {tid}: {e}", flush=True)
            continue
        scores = {} if full else dict(old.get("scores", {}))
        for p in res["papers"]:
            scores[p["id"]] = p.pop("_score")
        filestore.save_papers(res["papers"])
        now = db.now()
        filestore.write_json(theory_file(tid), {
            "id": tid, "query": res["query"], "found": res["found"], "papers": sorted(scores, key=lambda i: -scores[i]),
            "scores": scores, "years": res["years"] or old.get("years", {}), "seminal": seminal, "seminal_checked": checked,
            "fetched_at": now, "full_at": now if full else old.get("full_at", "")})
        done += 1
        n_papers += len(res["papers"])
        n_seminal += bool(seminal)
        print(f"  {tid:<24} {'full' if full else 'new '} {len(res['papers']):>4} kept of {res['found']:>6}"
              f"  founding paper: {'found' if seminal else '-'}", flush=True)
        if s.budget_low:                        # type: ignore[attr-defined]
            stopped = "OpenAlex daily budget nearly used; the rest continue next run"
            break
        time.sleep(0.5)
    out = {"theories_searched": done, "papers_kept": n_papers, "founding_papers": n_seminal}
    if stopped:
        out["stopped"] = stopped
    return [out]
