"""Research papers and theses for every topic, from OpenAlex (free index of 250M+ scholarly works).

For each category and product in config/taxonomy.toml it searches titles and abstracts for
  (topic terms) AND (India OR Indian) AND (the consumer angle of the sector)
pages through the results, keeps every paper that passes the relevance rules, and stores
for each one:
- the abstract (OpenAlex ships it as a word index; it is rebuilt word for word),
- key findings: sentences copied unchanged from the abstract (its "Findings" part if it has
  one, else sentences that report results). Nothing is paraphrased or generated.
- theories: ids from config/theories.toml that the abstract names.

Budget: without a key OpenAlex gives every IP address $0.10 a day (about 90 searches).
Set OPENALEX_API_KEY for a personal $1 a day. Products are refreshed oldest first, so a run
cut short by the budget carries on the next day.

It also stores how many matching papers appeared each year (research trend).
New papers are added monthly (only works added to OpenAlex since the last search); the
whole search is redone every 6 months. Stored as text files (pipeline/filestore.py).

  python -m pipeline.run collect papers                 # topics that are due
  python -m pipeline.run collect papers --products shampoo,upi
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone

import requests

from .. import db, filestore
from ..config import load_industries, load_products
from ..products import count_mentions, mentions, search_query, theories_in, theories_version

API = "https://api.openalex.org/works"
UA = "vc-insights-research-db/0.1 (open-source research tool; github.com/sainiksharvesh-byte/vc-insights)"
PER_PAGE = 200          # OpenAlex maximum
MAX_PAGES = 5           # at most 1,000 candidates per topic per search
MIN_KEEP_PER_PAGE = 3   # stop paging when a page adds fewer relevant papers than this
REFRESH_DAYS = 30       # look for newly added papers monthly
FULL_REFRESH_DAYS = 180 # re-run the whole search (citations, rankings) twice a year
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


def to_paper(w: dict) -> dict:
    title = (w.get("display_name") or w.get("title") or "").strip()
    abstract = rebuild_abstract(w.get("abstract_inverted_index"))
    loc = w.get("primary_location") or {}
    return {
        "id": w["id"].rsplit("/", 1)[-1],
        "doi": w.get("doi"),
        "title": title,
        "year": w.get("publication_year"),
        "type": w.get("type"),
        "venue": (loc.get("source") or {}).get("display_name"),
        "authors": [a["author"]["display_name"] for a in (w.get("authorships") or [])[:4] if a.get("author")],
        "cited_by": w.get("cited_by_count") or 0,
        "abstract": abstract,
        "oa_url": (w.get("open_access") or {}).get("oa_url"),
        "findings": key_findings(abstract),
        "theories": theories_in(title + " " + abstract),
        "theories_v": theories_version(),
        "fetched_at": db.now(),
    }


def score(p: dict, relevance_norm: float, pid: str) -> float:
    """Mostly search relevance, then citations; a bonus when the title names the product and India."""
    return round(relevance_norm + 0.15 * math.log10(1 + p["cited_by"]) + 0.3 * mentions(p["title"], pid)
                 + 0.3 * bool(re.search(r"\bIndia", INDIA_PALE_ALE.sub("", p["title"]))), 4)


def _params(q: str, extra: str = "") -> dict:
    params = {"filter": f"title_and_abstract.search:{q},from_publication_date:2005-01-01,has_abstract:true,"
                        f"type:article|review|book-chapter|preprint|dissertation{extra}"}
    if os.environ.get("OPENALEX_API_KEY"):
        params["api_key"] = os.environ["OPENALEX_API_KEY"]
    return params


def fetch_topic(session, pid: str, topic: dict, sector: str, since: str | None) -> dict:
    """All relevant papers for a topic (or only those added to OpenAlex since `since`).

    Pages through results by relevance and stops when a page yields almost nothing relevant."""
    q = search_query(topic, sector)
    extra = f",from_created_date:{since[:10]}" if since else ""
    found, kept, seen = 0, [], set()
    for page in range(MAX_PAGES):
        params = {**_params(q, extra), "sort": "relevance_score:desc", "per-page": PER_PAGE,
                  "select": SELECT, "page": page + 1}
        data = _get(session, params)
        found = data.get("meta", {}).get("count", 0)
        results = data.get("results", [])
        top = max((w.get("relevance_score") or 0 for w in results), default=1) or 1
        if page == 0:
            first_top = top
        n_page = 0
        for w in results:
            p = to_paper(w)
            key = _norm_title(p["title"])
            if not p["title"] or key in seen or len(p["abstract"]) < 200 or not relevant(p["title"], p["abstract"], pid):
                continue
            seen.add(key)
            p["_score"] = score(p, (w.get("relevance_score") or 0) / first_top, pid)
            kept.append(p)
            n_page += 1
        # numbered pages: OpenAlex refuses cursor paging (HTTP 401) on later pages without a key
        if len(results) < PER_PAGE or n_page < MIN_KEEP_PER_PAGE:
            break
    years = {}
    if not since:                            # research volume per year, for the trend chart
        g = _get(session, {**_params(q), "group_by": "publication_year"})
        years = {str(x["key"]): x["count"] for x in g.get("group_by", []) if str(x["key"]).isdigit()}
    return {"query": q, "found": found, "papers": kept, "years": years}


def store_topic(pid: str, result: dict, full: bool) -> int:
    """Save papers and the topic's ranked list. Incremental results are added to the list."""
    old = filestore.load_topic(pid) or {}
    scores = {} if full else dict(old.get("scores", {}))
    for p in result["papers"]:
        scores[p["id"]] = p.pop("_score")
    filestore.save_papers(result["papers"])
    now = db.now()
    filestore.write_json(filestore.topic_file(pid), {
        "id": pid, "query": result["query"], "found": result["found"],
        "papers": sorted(scores, key=lambda i: -scores[i]), "scores": scores,
        "years": result["years"] or old.get("years", {}),
        "fetched_at": now, "full_at": now if full else old.get("full_at", ""),
    })
    return len(result["papers"])


def due_topics(only: list[str] | None = None) -> list[tuple[str, bool]]:
    """[(topic, full_refresh)] in order: never searched, then the most out of date."""
    topics = load_products()
    if only:
        return [(t, True) for t in only if t in topics]
    state = filestore.load_topics()
    now = datetime.now(timezone.utc)
    due = []
    for t in topics:
        s = state.get(t) or {}
        full_due = s.get("full_at", "") < (now - timedelta(days=FULL_REFRESH_DAYS)).isoformat()
        inc_due = s.get("fetched_at", "") < (now - timedelta(days=REFRESH_DAYS)).isoformat()
        if full_due or inc_due:
            due.append((t, full_due, s.get("full_at", ""), s.get("fetched_at", "")))
    due.sort(key=lambda x: (bool(x[2]), x[2] if x[1] else "9", x[3]))
    return [(t, full) for t, full, _, _ in due]


def retag() -> int:
    """Tag stored papers again with the current theory list (after config/theories.toml changes). No network."""
    v, todo = theories_version(), []
    for p in filestore.load_papers().values():
        if p.get("theories_v") != v:
            p["theories"], p["theories_v"] = theories_in(p["title"] + " " + (p.get("abstract") or "")), v
            todo.append(p)
    filestore.save_papers(todo)
    return len(todo)


def refilter() -> int:
    """Apply the current relevance rules to stored papers (no network). Returns links dropped."""
    papers, gone = filestore.load_papers(), 0
    for pid, t in filestore.load_topics().items():
        if pid not in load_products():
            continue
        keep = [i for i in t["papers"] if i in papers and relevant(papers[i]["title"], papers[i]["abstract"] or "", pid)]
        gone += len(t["papers"]) - len(keep)
        t["papers"], t["scores"] = keep, {i: t["scores"][i] for i in keep if i in t.get("scores", {})}
        filestore.write_json(filestore.topic_file(pid), t)
    return gone


def run(conn=None, client=None, args=None) -> list[dict]:
    only = None
    if args is not None and getattr(args, "products", None):
        only = [p.strip() for p in args.products.split(",") if p.strip()]
    limit = getattr(args, "limit", None) if args is not None else None
    topics, inds = load_products(), load_industries()
    session = requests.Session()
    session.headers["User-Agent"] = UA
    session.budget_low = False                  # type: ignore[attr-defined]
    done, n_papers, stopped = [], 0, None
    for pid, full in due_topics(only)[: limit or None]:
        sector = inds.get(topics[pid]["industry"], {}).get("sector", "default")
        since = None if full else (filestore.load_topic(pid) or {}).get("fetched_at")
        try:
            result = fetch_topic(session, pid, topics[pid], sector, since)
        except BudgetExhausted as e:
            stopped = str(e)
            break
        n = store_topic(pid, result, full)
        done.append(f"{pid}:{n}")
        n_papers += n
        print(f"  {pid:<24} {'full' if full else 'new '} {n:>4} relevant of {result['found']} matches", flush=True)
        if session.budget_low:                  # type: ignore[attr-defined]
            stopped = "OpenAlex daily budget nearly used; the rest continue next run"
            break
        time.sleep(0.5)
    out = {"topics_searched": len(done), "papers_kept": n_papers, "detail": done[:400]}
    if stopped:
        out["stopped"] = stopped
    return [out]


