"""Indian companies from Wikipedia's category tree (free, official MediaWiki API, CC BY-SA).

Wikipedia files every company article under categories such as "Ice cream brands", "Cosmetics
companies of India", "Online retailers of India" or "Financial technology companies of India". This
walks the trees under a set of Indian company categories, keeps every article with the trail of
categories that led to it, and links it to its Wikidata item (pageprops). The category trail places
the company in an industry (and often a product) even when Wikidata's own statements are thin.

Categories outside the database's scope (mining, defence, construction, law firms, energy and the
like) are not followed.

  data/companies/wikipedia.json   {Q-id: {"title", "cats": [category names], "industry"}}

  python -m pipeline.run collect wiki-companies
"""
from __future__ import annotations

import re
import time

import requests

from .. import filestore
from ..config import DATA_DIR
from .companies_wd import UA

API = "https://en.wikipedia.org/w/api.php"
ROOTS = [
    "Companies of India by industry", "Online companies of India", "Internet properties of India",
    "Indian brands", "Retail companies of India", "Financial services companies of India",
    "Financial technology companies of India", "Banks of India", "Insurance companies of India",
    "Restaurant chains in India", "Hospitality companies of India", "Educational technology companies of India",
    "Indian companies established in 2010", "Indian companies established in 2011", "Indian companies established in 2012",
    "Indian companies established in 2013", "Indian companies established in 2014", "Indian companies established in 2015",
    "Indian companies established in 2016", "Indian companies established in 2017", "Indian companies established in 2018",
    "Indian companies established in 2019", "Indian companies established in 2020", "Indian companies established in 2021",
    "Indian companies established in 2022", "Indian companies established in 2023", "Indian companies established in 2024",
    "Indian companies established in 2025", "Indian companies established in 2026",
]
MAX_DEPTH = 4
SKIP = re.compile(r"\b(people|lists?|employees|executives|founders|templates?|stubs?|defence|defense|military|mining|metal|steel|"
                  r"cement|construction|civil engineering|architecture|architects|law firms|lawyers|energy|power|electricity|"
                  r"oil|petroleum|natural gas|utilities|shipbuilding|shipyards|aerospace|chemical|infrastructure|real estate|"
                  r"news agencies|newspapers|magazines|radio|films? (?:by|about)|television series|songs|albums|video games by|"
                  r"buildings|structures|sports teams|clubs|cricket|football|universities|colleges|schools|hospitals in|"
                  r"temples|museums|government ministries|political|by city|by state|in fiction)\b", re.I)
# category words -> industry (first match wins; checked on the whole trail, most specific first)
INDUSTRY = [
    ("alcoholic_beverages", r"brewer|beer|distiller|whisk|wine|liquor|alcoholic|spirits"),
    ("payments", r"payment|wallet|upi"),
    ("digital_lending", r"lending|loan|credit"),
    ("nbfc_lending", r"non-banking|microfinance|nbfc|housing finance"),
    ("insurance", r"insur"),
    ("wealth_broking", r"brokerage|broker|stock|asset management|mutual fund|investment management|wealth"),
    ("banking", r"\bbanks?\b|banking"),
    ("fintech_infrastructure", r"financial technology|fintech"),
    ("eyewear", r"eyewear|optical"),
    ("footwear", r"footwear|shoe"),
    ("jewellery_accessories", r"jewel|watch|luggage|handbag|accessor"),
    ("beauty_personal_care", r"cosmetic|beauty|personal care|hair care|skin care|perfume|fragrance|toiletr|oral hygiene"),
    ("fashion_apparel", r"cloth|apparel|fashion|garment|textile brands|sportswear|lingerie|saree"),
    ("pet_care", r"\bpet\b|pet food|veterinar"),
    ("baby_kids", r"\btoy|baby|children's"),
    ("restaurants_food_service", r"restaurant|fast food|cafe|coffeehouse|food delivery|catering|bakeries"),
    ("food_beverage", r"food|drink|beverage|dairy|ice cream|confection|snack|tea|coffee|spice|bottled water|sugar|chocolate"),
    ("health_wellness", r"ayurved|nutrition|dietary supplement|wellness|fitness|herbal"),
    ("healthcare_services", r"health ?care|hospital networks|diagnostic|pharmac|medical|telemedicine|health technology"),
    ("home_kitchen", r"furniture|home appliance|kitchen|household|mattress|paint|home improvement|cookware"),
    ("consumer_electronics", r"electronics|mobile phone|smartphone|consumer electronic|computer hardware|audio"),
    ("ecommerce_quick_commerce", r"online retail|e-commerce|ecommerce|retail|supermarket|department store|grocery|marketplace"),
    ("travel_hospitality", r"hotel|hospitality|travel|airline|tourism|resort|homestay"),
    ("education", r"education|edtech|coaching|e-learning|test preparation"),
    ("media_entertainment", r"media|entertainment|streaming|music|gaming|video game|publishing|film production|ott|esports"),
    ("mobility", r"automotive|vehicle|motorcycle|scooter|car manufacturer|ridesharing|ride-hailing|bus|electric vehicle|car rental"),
]
_IND = [(i, re.compile(rx, re.I)) for i, rx in INDUSTRY]


def industry_of(cats: list[str]) -> str:
    for iid, rx in _IND:
        if any(rx.search(c) for c in cats):
            return iid
    return ""


def _get(s, **params):
    params.update(format="json", formatversion=2)
    for attempt in range(3):
        r = s.get(API, params=params, timeout=60)
        if r.status_code in (429, 503):
            time.sleep(30)
            continue
        r.raise_for_status()
        time.sleep(0.5)
        return r.json()
    r.raise_for_status()


def members(s, cat: str):
    cont = {}
    while True:
        d = _get(s, action="query", list="categorymembers", cmtitle=f"Category:{cat}", cmtype="page|subcat",
                 cmnamespace="0|14", cmlimit=500, **cont)
        yield from d.get("query", {}).get("categorymembers", [])
        if "continue" not in d:
            break
        cont = {"cmcontinue": d["continue"]["cmcontinue"]}


def crawl(s) -> dict[str, list[str]]:
    """{article title: category trail} for every article under ROOTS."""
    pages: dict[str, list[str]] = {}
    seen = set()
    stack = [(r, [r], 0) for r in ROOTS]
    while stack:
        cat, trail, depth = stack.pop()
        if cat in seen:
            continue
        seen.add(cat)
        for m in members(s, cat):
            t = m["title"]
            if m["ns"] == 14:
                name = t.split(":", 1)[1]
                if depth < MAX_DEPTH and not SKIP.search(name):
                    stack.append((name, trail + [name], depth + 1))
            elif m["ns"] == 0 and not t.startswith("List of"):
                old = pages.get(t)
                pages[t] = sorted(set((old or []) + trail[1:] + [cat] if trail[1:] else (old or []) + [cat]))
    return pages


def qids(s, titles: list[str]) -> dict[str, str]:
    out = {}
    for i in range(0, len(titles), 50):
        d = _get(s, action="query", prop="pageprops", ppprop="wikibase_item", titles="|".join(titles[i:i + 50]), redirects=1)
        for p in d.get("query", {}).get("pages", []):
            q = (p.get("pageprops") or {}).get("wikibase_item")
            if q:
                out[p["title"]] = q
    return out


def run(conn=None, client=None, args=None) -> list[dict]:
    s = requests.Session()
    s.headers["User-Agent"] = UA
    pages = crawl(s)
    ids = qids(s, sorted(pages))
    out = {}
    for title, q in ids.items():
        cats = pages.get(title, [])
        out[q] = {"title": title, "cats": cats, "industry": industry_of(cats)}
    filestore.write_json(DATA_DIR / "companies" / "wikipedia.json", out)
    return [{"articles": len(pages), "linked": len(out), "with_industry": sum(1 for v in out.values() if v["industry"])}]


def load() -> dict[str, dict]:
    return filestore.read_json(DATA_DIR / "companies" / "wikipedia.json", {}) or {}
