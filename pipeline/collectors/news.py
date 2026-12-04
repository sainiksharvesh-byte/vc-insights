"""News headlines for every topic, from Google News RSS (India edition).

Two searches per topic:
- business: (topic terms) India + launch / brand / startup / funding / acquisition / IPO /
  market share / revenue / expansion. Finds leading players, new entrants, deals.
- consumer: (topic terms) India + trend / consumers / demand / premium / survey.

A headline is kept only if it names the topic itself (the search also matches article
bodies). Only the headline, source, date and link are stored; articles are not downloaded.
Each headline gets an event type from its wording (event_type), e.g. funding, acquisition,
launch, regulation, buyer guide.

The first search for a topic covers the past year; later ones the past week (the daily run).
Google returns at most ~100 items per search, so history builds up from daily runs.

  python -m pipeline.run collect news                  # topics due (not searched today)
  python -m pipeline.run collect news --products shampoo,upi
"""
from __future__ import annotations

import hashlib
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

from .. import filestore
from ..config import load_products
from ..products import mentions

RSS = "https://news.google.com/rss/search"
UA = "vc-insights-research-db/0.1 (open-source research tool; github.com/sainiksharvesh-byte/vc-insights)"
DELAY = 5.0          # Google News refuses (429) after ~80 quick searches; news-collect.yml spreads the rest over the day
BUSINESS = ("(launch OR launches OR brand OR startup OR D2C OR funding OR raises OR acquires OR acquisition "
            "OR stake OR IPO OR \"market share\" OR revenue OR sales OR expansion OR stores OR enters)")
CONSUMER = "(trend OR trends OR consumers OR demand OR premium OR survey OR shoppers OR buyers)"

# Event types, checked in this order; the first match wins.
EVENTS = [
    ("funding", r"\b((?:raises?|raised) (?:\S+ ){0,3}?(?:rs\.?|inr|usd|₹|\$|£|€|crore|cr\b|million|mn\b|funding|capital|seed|series)|funding|seed round|pre-seed|series [a-f]\b|secures? \S+ (?:crore|cr|million|mn)|"
                r"investment led by|backed by|bags? \S+ (?:crore|cr|million|mn)|valuation|unicorn)"),
    ("acquisition", r"\b(acquires?|acquired|acquisition|buys? (?:out|majority|stake)|stake in|merger|merges|"
                    r"takeover|to buy|picks up \S+ stake|divest|sells? (?:its )?(?:brand|business|stake))"),
    ("ipo", r"\b(IPO|DRHP|listing|lists on|goes public|public issue)\b"),
    ("marketing", r"\b(campaign|ad film|brand ambassador|ropes in|endorse\w*|sponsor\w*|influencer|ad spends?)"),
    ("launch", r"\b(launch(?:es|ed)?|introduces?|unveils?|debuts?|rolls out|forays?|enters?|entry into|"
               r"new brand|new range|new variant|expands? (?:into|(?:\w+ ){0,3}(?:portfolio|range))|opens? (?:its )?(?:first|new))"),
    ("financials", r"\b(revenue|profit|loss|net sales|quarterly|Q[1-4]\b|FY\d{2}|results|margin|volume growth|forecast|guidance|earnings|"
                   r"sales (?:grow|rise|fall|decline|up|down))"),
    ("regulation", r"\b(FSSAI|CDSCO|SEBI|RBI|IRDAI|CCI|BIS|GST|ban(?:s|ned)?|regulat\w+|guidelines?|norms|"
                   r"notice|penalt\w+|fine[ds]?|recall|court|tax|rules?|labels?|labelling|labeling|mandatory)\b"),
    ("market", r"\b(market (?:size|share|leader|to reach|worth|grow)|CAGR|industry report|category grows?|"
               r"segment grows?|demand (?:for|rises|surges|falls))"),
    ("partnership", r"\b(partners?(?:hip)?|ties up|tie-up|collaborat\w+|joins hands|signs|alliance|distribution deal)"),
    ("buyer_guide", r"\b(best \d*|top \d+|\d+ best|review:?|how to|tips|ways to|you (?:should|must|need)|"
                    r"under (?:rs\.?|₹)|for (?:men|women) in 20\d\d|according to (?:dermatologists|experts)|"
                    r"\d+ \w+ (?:to consider|worth buying|to try)|tried and tested|picks?\b|routine|secret behind|worth buying|"
                    r"(?:our|my|editors?'?) favou?rites?|expert-loved|rivals? (?:expensive|pricey)|you can buy)"),
]
EVENT_RE = [(name, re.compile(rx, re.I)) for name, rx in EVENTS]
EVENT_NAMES = {"funding": "Funding", "acquisition": "M&A", "ipo": "IPO", "launch": "Launch / entry",
               "financials": "Results", "regulation": "Regulation", "market": "Market", "partnership": "Partnership",
               "marketing": "Marketing", "buyer_guide": "Buyer guide", "other": "Other"}
BUSINESS_EVENTS = {"funding", "acquisition", "ipo", "launch", "financials", "partnership", "market", "regulation"}


def event_type(title: str) -> str:
    for name, rx in EVENT_RE:
        if rx.search(title):
            return name
    return "other"


def clean_title(title: str, source: str | None) -> str:
    """Google appends ' - Source' to titles."""
    t = (title or "").strip()
    if source and t.endswith(" - " + source):
        t = t[: -len(source) - 3].rstrip()
    return re.sub(r"\s+", " ", t)


def article_id(title: str, source: str) -> str:
    """Same headline from the same outlet = same article, whatever the link."""
    key = re.sub(r"[^a-z0-9]+", " ", (title + "|" + source).lower()).strip()
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def topic_terms(topic: dict) -> str:
    terms = topic.get("news") or topic["terms"][:4]
    return "(" + " OR ".join(f'"{t}"' if (" " in t or "-" in t) else t for t in terms) + ")"


def search(session, q: str) -> list[dict]:
    r = session.get(RSS, params={"q": q, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"}, timeout=40)
    if r.status_code in (403, 429, 503):
        raise RuntimeError(f"Google News refused (HTTP {r.status_code}); stopping politely for today")
    r.raise_for_status()
    out = []
    for it in ET.fromstring(r.content).iter("item"):
        source = (it.findtext("source") or "").strip()
        title = clean_title(it.findtext("title"), source)
        try:
            published = parsedate_to_datetime(it.findtext("pubDate")).astimezone(timezone.utc).isoformat(timespec="seconds")
        except (TypeError, ValueError):
            continue
        out.append({"title": title, "source": source, "published": published, "link": it.findtext("link") or ""})
    return out


def collect_topic(session, tid: str, topic: dict, first: bool) -> list[dict]:
    window = "when:1y" if first else "when:7d"
    terms = topic_terms(topic)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    kept: dict[str, dict] = {}
    for kind, angle in (("business", BUSINESS), ("consumer", CONSUMER)):
        for item in search(session, f"{terms} India {angle} {window}"):
            if not mentions(item["title"], tid):          # must name the topic in the headline
                continue
            aid = article_id(item["title"], item["source"])
            kept[aid] = {"id": aid, **item, "topics": [tid], "event": event_type(item["title"]),
                         "query": kind, "first_seen": now}
        time.sleep(DELAY)
    return list(kept.values())


def run(conn=None, client=None, args=None) -> list[dict]:
    topics = load_products()
    only = [p.strip() for p in (getattr(args, "products", None) or "").split(",") if p.strip()] if args else []
    limit = getattr(args, "limit", None) if args is not None else None
    state_path = filestore.NEWS / "state.json"
    state = filestore.read_json(state_path, {})
    today = datetime.now(timezone.utc).date().isoformat()
    due = only or sorted((t for t in topics if state.get(t, "")[:10] < today), key=lambda t: state.get(t, ""))
    session = requests.Session()
    session.headers["User-Agent"] = UA
    new = upd = done = 0
    stopped = None
    for tid in due[: limit or None]:
        try:
            items = collect_topic(session, tid, topics[tid], first=tid not in state)
        except RuntimeError as e:
            stopped = str(e)
            break
        n, u = filestore.save_articles(items)
        new, upd, done = new + n, upd + u, done + 1
        state[tid] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        filestore.write_json(state_path, state)
        print(f"  {tid:<24} {len(items):>3} headlines ({n} new)", flush=True)
    out = {"topics_searched": done, "new_headlines": new, "updated": upd}
    if stopped:
        out["stopped"] = stopped
    return [out]
