"""Company facts from Wikidata (free, open, official API; the Wikimedia user-agent names the public site).

Two ways in:
1. Discovery: Indian companies and brands, found with Wikidata's search (statement filters such as
   "country = India and has an industry"), a few hundred results per page.
2. Names from the news, the shelves and the brand directory: every company or brand found there is looked up by name and
   linked only when a Wikidata label or alias equals the name exactly and the item is a business
   (it has an industry, headquarters, products, listing, founders, parent, revenue or employees, or is
   an instance of a business type). People and places are never linked.

For each company it keeps: description, type, industry, products, founded, headquarters, founders,
CEO, parent and owners, subsidiaries, stock exchange and ticker, ISIN, LEI, website, English Wikipedia
article, and figures with their dates (employees, revenue, net profit, total assets, market value).
Figures are Wikidata's, with the year they refer to; the site says so.

  data/companies/wd/NN.jsonl     one record per company (id = Q-number), shards by number
  data/companies/lookup.json     {normalised name: {"id": Q or "", "at"}}  (misses are retried after 30 days)

  python -m pipeline.run collect companies
"""
from __future__ import annotations

import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone

import requests

from .. import filestore
from ..config import DATA_DIR

API = "https://www.wikidata.org/w/api.php"
UA = "IndiaConsumerInsightsResearch/1.0 (https://sainiksharvesh-byte.github.io/vc-insights/; non-commercial, low volume)"
DELAY = 1.0
REFRESH_DAYS = 30
BUDGET_S = 40 * 60        # one run stops after this; the next run carries on (everything is saved as it goes)
SHARDS = 16

DISCOVER = [   # Wikidata search queries: Indian businesses
    "haswbstatement:P17=Q668 haswbstatement:P452",
    "haswbstatement:P17=Q668 haswbstatement:P414",
    "haswbstatement:P17=Q668 haswbstatement:P1056",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q4830453",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q891723",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q6881511",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q783794",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q431289",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q1589009",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q22687",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q650241",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q778575",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q1058914",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q161726",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q658255",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q507619",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q270791",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q15911314",
    "haswbstatement:P17=Q668 haswbstatement:P159",
    "haswbstatement:P17=Q668 haswbstatement:P112",
    "haswbstatement:P17=Q668 haswbstatement:P1128",
    "haswbstatement:P17=Q668 haswbstatement:P2139",
    "haswbstatement:P17=Q668 haswbstatement:P749",
    "haswbstatement:P17=Q668 haswbstatement:P169",
    "haswbstatement:P17=Q668 haswbstatement:P946",
    "haswbstatement:P495=Q668 haswbstatement:P31=Q431289",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q18388277",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q1331793",
    "haswbstatement:P17=Q668 haswbstatement:P31=Q46970",
]
BUSINESS_PROPS = {"P452", "P414", "P1056", "P159", "P112", "P1128", "P2139", "P749", "P127", "P355", "P169", "P946", "P1278"}
BUSINESS_TYPES = {"Q4830453", "Q891723", "Q6881511", "Q783794", "Q431289", "Q1589009", "Q22687", "Q650241", "Q778575",
                  "Q1058914", "Q161726", "Q658255", "Q507619", "Q270791", "Q15911314", "Q167037", "Q18388277",
                  "Q1331793", "Q730038", "Q1616075", "Q2401749", "Q46970", "Q1076968"}
NOT_BUSINESS = {"Q163740", "Q79913", "Q3918", "Q2385804", "Q5", "Q515", "Q486972", "Q6256", "Q3624078", "Q1093829", "Q13442814", "Q16521", "Q4167410"}
ITEM_PROPS = {"type": "P31", "industry": "P452", "products": "P1056", "hq": "P159", "founders": "P112", "ceo": "P169",
              "parent": "P749", "owners": "P127", "subsidiaries": "P355", "exchange": "P414", "country": "P17"}
FIGURES = {"employees": "P1128", "revenue": "P2139", "net_profit": "P2295", "assets": "P2403", "market_cap": "P2226"}
CURRENCY = {"Q80524": "INR", "Q4917": "USD", "Q4916": "EUR", "Q25224": "GBP", "Q8146": "JPY"}


def _dir():
    return DATA_DIR / "companies"


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower().replace("’", "'").replace("&", " and ")
    s = re.sub(r"\b(ltd|limited|pvt|private|inc|corp|corporation|plc|llp)\b\.?", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    t = re.sub(r" india$", "", s)                # "Nestle India" is Nestle's Indian arm; "India Gate" stays
    return t or s


def shard(qid: str):
    return _dir() / "wd" / f"{int(qid[1:]) % SHARDS:02d}.jsonl"


def load_all() -> dict[str, dict]:
    out = {}
    for f in sorted((_dir() / "wd").glob("*.jsonl")):
        out.update(filestore.read_jsonl(f))
    return out


def save(records: list[dict]) -> None:
    by = {}
    for r in records:
        by.setdefault(shard(r["id"]), []).append(r)
    for path, rs in by.items():
        cur = filestore.read_jsonl(path)
        for r in rs:
            cur[r["id"]] = r
        filestore.write_jsonl(path, cur)


def _get(s, **params):
    params.setdefault("format", "json")
    for attempt in range(3):
        r = s.get(API, params=params, timeout=60)
        if r.status_code in (429, 503):
            time.sleep(min(int(r.headers.get("retry-after", "30") or 30), 120))
            continue
        r.raise_for_status()
        time.sleep(DELAY)
        return r.json()
    r.raise_for_status()


def discover(s) -> set[str]:
    ids = set()
    for q in DISCOVER:
        off = 0
        while off is not None and off < 10000:
            d = _get(s, action="query", list="search", srsearch=q, srlimit=500, sroffset=off, srprop="")
            ids.update(x["title"] for x in d["query"]["search"])
            off = (d.get("continue") or {}).get("sroffset")
    return ids


def _val(snak):
    return (snak.get("datavalue") or {}).get("value")


def _qids(claims, p):
    out = []
    for c in claims.get(p, []):
        if c.get("rank") == "deprecated":
            continue
        v = _val(c["mainsnak"])
        if isinstance(v, dict) and v.get("id"):
            out.append(v["id"])
    return out


def _time(c, prop="P585"):
    for q in (c.get("qualifiers") or {}).get(prop, []):
        v = _val(q)
        if v and v.get("time"):
            return v["time"][1:5]
    return ""


def _figures(claims, p):
    out = []
    for c in claims.get(p, []):
        if c.get("rank") == "deprecated":
            continue
        v = _val(c["mainsnak"])
        if not isinstance(v, dict) or "amount" not in v:
            continue
        unit = v.get("unit", "").rsplit("/", 1)[-1]
        out.append({"value": float(v["amount"]), "unit": CURRENCY.get(unit, "" if unit in ("1", "") else unit),
                    "year": _time(c)})
    out.sort(key=lambda x: x["year"])
    return out


def is_business(e: dict) -> bool:
    cl = e.get("claims", {})
    types = set(_qids(cl, "P31"))
    if types & NOT_BUSINESS:
        return False
    return bool(types & BUSINESS_TYPES) or bool(BUSINESS_PROPS & set(cl))


def to_record(e: dict) -> dict:
    cl = e.get("claims", {})
    r = {"id": e["id"], "name": (e.get("labels", {}).get("en") or {}).get("value", ""),
         "aliases": [a["value"] for a in e.get("aliases", {}).get("en", [])][:12],
         "description": (e.get("descriptions", {}).get("en") or {}).get("value", ""),
         "wiki": (e.get("sitelinks", {}).get("enwiki") or {}).get("title", "")}
    for k, p in ITEM_PROPS.items():
        r[k] = _qids(cl, p)
    inc = [(_val(c["mainsnak"]) or {}).get("time", "") for c in cl.get("P571", [])]
    r["founded"] = min((t[1:5] for t in inc if t), default="")
    r["dissolved"] = any(cl.get(p) for p in ("P576",))
    tick = []
    for c in cl.get("P414", []):
        for q in (c.get("qualifiers") or {}).get("P249", []):
            if _val(q):
                tick.append(_val(q))
    tick += [_val(c["mainsnak"]) for c in cl.get("P249", []) if isinstance(_val(c["mainsnak"]), str)]
    r["tickers"] = list(dict.fromkeys(tick))
    for k, p in (("website", "P856"), ("isin", "P946"), ("lei", "P1278")):
        vals = [_val(c["mainsnak"]) for c in cl.get(p, []) if isinstance(_val(c["mainsnak"]), str)]
        r[k] = vals[0] if vals else ""
    for k, p in FIGURES.items():
        r[k] = _figures(cl, p)
    r["fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return r


def fetch(s, ids: list[str], trusted: frozenset = frozenset()) -> list[dict]:
    """Records for business items; `trusted` ids (filed under a company category on Wikipedia) need only
    not be a person, place or the like."""
    out = []
    for i in range(0, len(ids), 50):
        d = _get(s, action="wbgetentities", ids="|".join(ids[i:i + 50]), props="labels|descriptions|aliases|claims|sitelinks",
                 languages="en", sitefilter="enwiki")
        for e in d.get("entities", {}).values():
            if "missing" in e:
                continue
            types = set(_qids(e.get("claims", {}), "P31"))
            if is_business(e) or (e["id"] in trusted and not types & NOT_BUSINESS):
                out.append(to_record(e))
    return out


def labels(s, ids: set[str]) -> dict[str, str]:
    out, ids = {}, sorted(ids)
    for i in range(0, len(ids), 50):
        d = _get(s, action="wbgetentities", ids="|".join(ids[i:i + 50]), props="labels", languages="en")
        for q, e in d.get("entities", {}).items():
            out[q] = (e.get("labels", {}).get("en") or {}).get("value", q)
    return out


def shelf_brands(min_packs: int = 2) -> set[str]:
    """Brands with at least two packs on Indian shelves (Open Food Facts family), for the name lookup."""
    from collections import Counter
    from .shelf import load_all as load_shelf
    n = Counter()
    for rec in load_shelf().values():
        for p in rec.get("packs", []):
            for b in p["brands"][:2]:
                n[b] += 1
    return {b for b, k in n.items() if k >= min_packs}


def directory_names() -> set[str]:
    """Every brand in the compiled brand directory, and its owner group, for the name lookup."""
    from ..directory import load
    d = load()
    return ({b["name"] for b in d.get("brands", [])} | {b["parent"] for b in d.get("brands", []) if b.get("parent")}
            | {m["name"] for m in d.get("mentions", [])})


class OutOfTime(Exception):
    pass


def lookup_names(s, names: list[str], known: dict[str, dict], deadline: float = float("inf")) -> dict[str, str]:
    """{normalised name: Q-id or ""} for names not looked up in the last 30 days."""
    have = filestore.read_json(_dir() / "lookup.json", {}) or {}
    cutoff = (datetime.now(timezone.utc) - timedelta(days=REFRESH_DAYS)).isoformat()
    by_norm = {}
    for q, r in known.items():                  # names first; short aliases (AIR, ACC) collide with other names
        by_norm.setdefault(norm(r["name"]), q)
    for q, r in known.items():
        for n in r.get("aliases", []):
            if len(norm(n)) > 4:
                by_norm.setdefault(norm(n), q)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    done = 0
    for name in names:
        if time.monotonic() > deadline:
            break
        k = norm(name)
        if not k or (k in have and (have[k]["id"] or have[k]["at"] >= cutoff)):
            continue
        if k in by_norm:
            have[k] = {"id": by_norm[k], "at": now}
            continue
        res = _get(s, action="query", list="search", srsearch=f'"{name.replace("|", " ")}"', srlimit=6, srprop="")
        hits = (res.get("query") or {}).get("search", [])          # a query Wikidata rejects counts as a miss
        qids = [h["title"] for h in hits if h["title"].startswith("Q")]
        found = ""
        if qids:
            d = _get(s, action="wbgetentities", ids="|".join(qids), props="labels|aliases|claims", languages="en")
            for q in qids:                       # keep search order (relevance)
                e = d["entities"].get(q, {})
                names_e = [(e.get("labels", {}).get("en") or {}).get("value", "")] + [
                    a["value"] for a in e.get("aliases", {}).get("en", []) if len(norm(a["value"])) > 4]
                if k in {norm(n) for n in names_e} and is_business(e):
                    found = q
                    break
        have[k] = {"id": found, "at": now}
        done += 1
        if done % 100 == 0:
            filestore.write_json(_dir() / "lookup.json", have)
    filestore.write_json(_dir() / "lookup.json", have)
    return {k: v["id"] for k, v in have.items()}


def fetch_save(s, ids: list[str], deadline: float, trusted: frozenset = frozenset()) -> int:
    """Fetch, label and save in chunks of 500 so a stopped run keeps what it got."""
    n = 0
    for i in range(0, len(ids), 500):
        if time.monotonic() > deadline:
            break
        recs = fetch(s, ids[i:i + 500], trusted)
        refs = {q for r in recs for k in ITEM_PROPS for q in r[k]}
        names = labels(s, refs)
        for r in recs:
            r["labels"] = {q: names.get(q, q) for k in ITEM_PROPS for q in r[k]}
        save(recs)
        n += len(recs)
    return n


def run(conn=None, client=None, args=None) -> list[dict]:
    s = requests.Session()
    s.headers["User-Agent"] = UA
    deadline = time.monotonic() + BUDGET_S
    known = load_all()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=REFRESH_DAYS)).isoformat()
    due = lambda ids: sorted(q for q in ids if known.get(q, {}).get("fetched_at", "") < cutoff)
    found, news_names, n = {}, [], 0
    try:
        from .wiki_companies import load as load_wiki
        wiki = frozenset(load_wiki())
        ids = discover(s) | wiki
        n += fetch_save(s, due(ids), deadline, wiki)
        known = load_all()
        news_names = sorted({n_["name"] for r in filestore.load_names().values() for n_ in r["names"]
                             if n_.get("kind", "company") in ("company", "brand")} | shelf_brands() | directory_names())
        found = lookup_names(s, news_names, known, deadline)
        n += fetch_save(s, due({q for q in found.values() if q}), deadline)
    except requests.HTTPError as e:
        return [{"stopped": f"Wikidata refused ({e}); stopping for today", "fetched": n}]
    return [{"discovered": len(ids), "fetched": n, "news_names_linked": sum(1 for v in found.values() if v),
             "news_names": len(news_names), "out_of_time": time.monotonic() > deadline}]
