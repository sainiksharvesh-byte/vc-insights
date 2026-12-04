"""Research papers for every product, from OpenAlex (free, open scholarly index).

For each product in config/products.toml it searches titles and abstracts for
  (product terms) AND (India OR Indian) AND (the consumer angle of the sector)
keeps the most relevant papers, and stores for each one:
- the abstract (OpenAlex ships it as a word index; it is rebuilt word for word),
- key findings: sentences copied unchanged from the abstract (its "Findings" part if it has
  one, else sentences that report results). Nothing is paraphrased or generated.
- theories: ids from config/theories.toml that the abstract names.

Budget: without a key OpenAlex gives every IP address $0.10 a day (about 90 searches).
Set OPENALEX_API_KEY for a personal $1 a day. Products are refreshed oldest first, so a run
cut short by the budget carries on the next day.

  python -m pipeline.run collect papers                 # products not searched for 30 days
  python -m pipeline.run collect papers --products beer,upi
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone

import requests

from .. import db
from ..config import load_industries, load_products
from ..products import count_mentions, mentions, search_query, theories_in

API = "https://api.openalex.org/works"
UA = "vc-insights-research-db/0.1 (open-source research tool; github.com/sainiksharvesh-byte/vc-insights)"
FETCH = 50         # candidates per product
KEEP = 15           # papers kept per product
REFRESH_DAYS = 30
SELECT = ("id,doi,title,display_name,publication_year,cited_by_count,abstract_inverted_index,"
          "primary_location,open_access,authorships,type,relevance_score")

HEADINGS = ["Purpose", "Design/methodology/approach", "Methodology", "Methods", "Method", "Approach",
            "Findings", "Results", "Research limitations/implications", "Limitations", "Practical implications",
            "Social implications", "Originality/value", "Originality", "Conclusions?", "Implications",
            "Background", "Objectives?", "Aims?", "Value"]
RESULT_CUES = re.compile(
    r"\b(results?|findings?|found|find|reveal(?:s|ed)?|indicate[sd]?|show(?:s|ed|n)?|suggest(?:s|ed)?|"
    r"demonstrate[sd]?|confirm(?:s|ed)?|significant(?:ly)?|positive(?:ly)?|negative(?:ly)?|"
    r"influence[sd]?|impact(?:s|ed)?|affect(?:s|ed)?|predict(?:s|ed)?|driv(?:e|es|en)|"
    r"associated|prefer(?:s|red)?|more likely|less likely)\b", re.I)
AIM_START = re.compile(r"^(this|the present|the current|our) (study|paper|research|article|chapter)\s+"
                       r"(aim(?:s|ed)?|seek(?:s)?|sought|attempt(?:s|ed)?|examin(?:es|ed)|investigat(?:es|ed)|explor(?:es|ed)|"
                       r"analy[sz](?:es|ed)|focus(?:es|ed)|is|was)\b"
                       r"|^(the )?(purpose|aim|objective)s? of this", re.I)


ANGLE_WORDS = re.compile(r"\b(consumers?|customers?|buy\w*|purchas\w*|preferences?|behaviou?r\w*|adopt\w*|"
                         r"intention\w*|usage|users?|attitudes?|perception\w*|loyalty|demand|choices?|"
                         r"satisfaction|trust|awareness|millennials?|gen ?z|youth|households?|shoppers?|"
                         r"investors?|borrowers?|patients?|viewers?|travell?ers?|tourists?|students?|"
                         r"marketing|brands?)\b", re.I)
# consumer research names its people: an abstract must talk about them at least twice
PEOPLE = re.compile(r"\b(consumers?|customers?|purchas\w*|buyers?|shoppers?|users?|adopt\w*|intention\w*|"
                    r"preferences?|investors?|borrowers?|patients?|viewers?|tourists?|households?|"
                    r"respondents?|millennials?|students?|travell?ers?|patrons?|subscribers?)\b", re.I)


INDIA_PALE_ALE = re.compile(r"\bIndian? pale ales?\b", re.I)   # a beer style, not the country


class BudgetExhausted(RuntimeError):
    pass


def rebuild_abstract(inv: dict | None) -> str:
    """OpenAlex stores abstracts as {word: [positions]}; put the words back in order."""
    if not inv:
        return ""
    words = sorted((p, w) for w, ps in inv.items() for p in ps)
    text = " ".join(w for _, w in words)
    return re.sub(r"\s+([,.;:!?)])", r"\1", text).strip()


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z(\"'“])", text)
    return [p.strip() for p in parts if len(p.strip()) > 25]


STRUCTURED = re.compile(r"^(Purpose|Background|Objectives?|Aims?|Introduction|Context)\b|Design/methodology/approach")


def _structured_part(text: str, wanted: tuple[str, ...]) -> str | None:
    """Text of one part of a structured abstract ("... Findings The results show ..."), only when
    the abstract really is structured (starts with Purpose/Background, or has the Emerald
    headings). A heading must start a sentence and be followed by a capitalised word."""
    if not STRUCTURED.search(text):
        return None
    heads = "|".join(HEADINGS)
    m = re.search(rf"(?:^|(?<=[.!?])\s+)(?:{'|'.join(wanted)})\s*[:.\-–]?\s+(?=[A-Z])(.+?)"
                  rf"(?=(?<=[.!?])\s+(?:{heads})\s*[:.\-–]?\s+[A-Z]|$)", text, re.S)
    return m.group(1).strip() if m else None


def key_findings(abstract: str, limit: int = 3) -> list[str]:
    """Sentences copied unchanged from the abstract that state what the study found."""
    if not abstract:
        return []
    part = _structured_part(abstract, ("Findings", "Results"))
    if part:
        return split_sentences(part)[:limit] or [part[:600]]
    picked = [s for s in split_sentences(abstract) if RESULT_CUES.search(s) and not AIM_START.search(s)]
    return picked[-limit:]          # results come late in an abstract


def _get(session: requests.Session, params: dict) -> dict:
    for attempt in range(3):
        r = session.get(API, params=params, timeout=60)
        if r.status_code == 429:
            remaining = r.headers.get("X-RateLimit-Remaining-USD")
            if remaining is not None and float(remaining) < 0.002:
                raise BudgetExhausted("OpenAlex daily budget used up; the rest continue next run")
            time.sleep(5 * (attempt + 1))       # per-second limit: slow down
            continue
        r.raise_for_status()
        left = r.headers.get("X-RateLimit-Remaining-USD")
        if left is not None and float(left) < 0.002:
            session.budget_low = True           # type: ignore[attr-defined]
        return r.json()
    raise BudgetExhausted("OpenAlex keeps refusing (HTTP 429); stopping for today")


def _norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def relevant(title: str, abstract: str, pid: str) -> bool:
    """Is this a study of the product's Indian consumers (not chemistry, not another country)?"""
    # The product must be what the paper is about: named in the title, or named at least
    # twice in the abstract of a paper whose title is about consumers or adoption.
    # (The search stems words loosely and matches passing mentions.)
    if not mentions(title, pid) and not (count_mentions(abstract, pid) >= 2 and ANGLE_WORDS.search(title)):
        return False
    both = INDIA_PALE_ALE.sub("", title + " " + abstract)
    if not re.search(r"\bIndia", both):
        return False
    if len(PEOPLE.findall(both)) < 2:                   # about consumers, not chemistry
        return False
    # the title itself is about people/adoption, or about India
    return bool(ANGLE_WORDS.search(title) or re.search(r"\bIndia", INDIA_PALE_ALE.sub("", title)))


def refilter(conn) -> int:
    """Apply the current relevance rules to stored papers (no network). Returns papers dropped."""
    gone = 0
    for pid, paper_id, title, abstract in conn.execute(
            "SELECT pp.product_id, p.id, p.title, p.abstract FROM paper_products pp "
            "JOIN papers p ON p.id = pp.paper_id").fetchall():
        if pid in load_products() and relevant(title, abstract or "", pid):
            continue
        conn.execute("DELETE FROM paper_products WHERE product_id=? AND paper_id=?", (pid, paper_id))
        gone += 1
    conn.execute("DELETE FROM papers WHERE id NOT IN (SELECT paper_id FROM paper_products)")
    for pid, abstract, title, paper_id in conn.execute("SELECT 0, abstract, title, id FROM papers").fetchall():
        conn.execute("UPDATE papers SET findings=?, theories=? WHERE id=?",
                     (json.dumps(key_findings(abstract or ""), ensure_ascii=False),
                      json.dumps(theories_in(title + " " + (abstract or ""))), paper_id))
    conn.commit()
    return gone


def fetch_product(session, pid: str, product: dict, sector: str) -> tuple[str, int, list[dict]]:
    q = search_query(product, sector)
    params = {"filter": f"title_and_abstract.search:{q},from_publication_date:2010-01-01,has_abstract:true,"
                        f"type:article|review|book-chapter|preprint",
              "sort": "relevance_score:desc", "per-page": FETCH, "select": SELECT}
    if os.environ.get("OPENALEX_API_KEY"):
        params["api_key"] = os.environ["OPENALEX_API_KEY"]
    data = _get(session, params)
    papers, seen = [], set()
    for w in data.get("results", []):
        title = (w.get("display_name") or w.get("title") or "").strip()
        abstract = rebuild_abstract(w.get("abstract_inverted_index"))
        key = _norm_title(title)
        if not title or key in seen or len(abstract) < 200 or not relevant(title, abstract, pid):
            continue
        seen.add(key)
        loc = w.get("primary_location") or {}
        papers.append({
            "id": w["id"].rsplit("/", 1)[-1],
            "doi": w.get("doi"),
            "title": title,
            "year": w.get("publication_year"),
            "venue": (loc.get("source") or {}).get("display_name"),
            "authors": [a["author"]["display_name"] for a in (w.get("authorships") or [])[:4] if a.get("author")],
            "cited_by": w.get("cited_by_count") or 0,
            "abstract": abstract,
            "oa_url": (w.get("open_access") or {}).get("oa_url"),
            "findings": key_findings(abstract),
            "theories": theories_in(title + " " + abstract),
            "relevance": w.get("relevance_score") or 0,
        })
    # mostly relevance, then citations: a well-cited paper on the topic ranks above a fringe one
    top = max((p["relevance"] for p in papers), default=1) or 1
    for p in papers:
        p["score"] = (p["relevance"] / top + 0.15 * math.log10(1 + p["cited_by"])
                      + 0.3 * mentions(p["title"], pid)                                   # about the product
                      + 0.3 * bool(re.search(r"\bIndia", INDIA_PALE_ALE.sub("", p["title"]))))  # about India
    papers.sort(key=lambda p: -p["score"])
    return q, data.get("meta", {}).get("count", 0), papers[:KEEP]


def store(conn, pid: str, query: str, found: int, papers: list[dict]) -> None:
    ts = db.now()
    conn.execute("DELETE FROM paper_products WHERE product_id=?", (pid,))
    for rank, p in enumerate(papers, 1):
        conn.execute(
            """INSERT INTO papers (id, doi, title, year, venue, authors, cited_by, abstract, oa_url, findings,
                                   theories, fetched_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET cited_by=excluded.cited_by, oa_url=excluded.oa_url,
                 findings=excluded.findings, theories=excluded.theories, abstract=excluded.abstract,
                 fetched_at=excluded.fetched_at""",
            (p["id"], p["doi"], p["title"], p["year"], p["venue"], json.dumps(p["authors"], ensure_ascii=False),
             p["cited_by"], p["abstract"], p["oa_url"], json.dumps(p["findings"], ensure_ascii=False),
             json.dumps(p["theories"]), ts))
        conn.execute("INSERT OR REPLACE INTO paper_products (paper_id, product_id, rank) VALUES (?, ?, ?)",
                     (p["id"], pid, rank))
    conn.execute("DELETE FROM papers WHERE id NOT IN (SELECT paper_id FROM paper_products)")
    conn.execute("INSERT OR REPLACE INTO paper_searches (product_id, query, found, kept, fetched_at) "
                 "VALUES (?, ?, ?, ?, ?)", (pid, query, found, len(papers), ts))
    conn.commit()


def due_products(conn, only: list[str] | None = None) -> list[str]:
    prods = load_products()
    if only:
        return [p for p in only if p in prods]
    last = {r[0]: r[1] for r in conn.execute("SELECT product_id, fetched_at FROM paper_searches")}
    cutoff = (datetime.now(timezone.utc) - timedelta(days=REFRESH_DAYS)).isoformat()
    due = [p for p in prods if last.get(p, "") < cutoff]
    return sorted(due, key=lambda p: last.get(p, ""))


def run(conn, client=None, args=None) -> list[dict]:
    only = None
    if args is not None and getattr(args, "products", None):
        only = [p.strip() for p in args.products.split(",") if p.strip()]
    prods, inds = load_products(), load_industries()
    session = requests.Session()
    session.headers["User-Agent"] = UA
    session.budget_low = False                  # type: ignore[attr-defined]
    done, papers, stopped = [], 0, None
    for pid in due_products(conn, only):
        sector = inds.get(prods[pid]["industry"], {}).get("sector", "default")
        try:
            q, found, kept = fetch_product(session, pid, prods[pid], sector)
        except BudgetExhausted as e:
            stopped = str(e)
            break
        store(conn, pid, q, found, kept)
        done.append(f"{pid}:{len(kept)}")
        papers += len(kept)
        print(f"  {pid:<24} {len(kept):>2} papers kept of {found} matches", flush=True)
        if session.budget_low:                  # type: ignore[attr-defined]
            stopped = "OpenAlex daily budget nearly used; the rest continue next run"
            break
        time.sleep(1.2)
    out = {"products_searched": len(done), "papers_kept": papers, "detail": done}
    if stopped:
        out["stopped"] = stopped
    return [out]
