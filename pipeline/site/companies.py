"""Every company in every segment: a registry built at site-build time, a profile page per company and a
screener. No network: it joins what the collectors stored.

Where companies come from
- Wikidata (collectors/companies_wd.py): Indian businesses and brands, placed in a segment when their
  description, type, industry or products name one of the database's products.
- The news: every company or brand the naming step found in an Indian business headline, placed in
  the segments of the headlines that name it. Linked to its Wikidata item when the name matched exactly.
- IPO filings read in full (linked to the filing analysis).

What each profile holds: facts (Wikidata, with their year), segments, news stories that name it, deals
read from headlines (amount, round, investors, valuation), investments it made, companies named most
often in the same segments (competitors by attention), research papers that name it, and charts.
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from ..collectors.companies_wd import load_all as load_wd, norm
from ..collectors.news import EVENT_NAMES
from ..deals import INR_PER_USD, money, parse
from ..directory import load as load_directory, variants
from ..finparse import parse as fin_parse
from .research import watch_button
from ..extract.news_names import GENERIC, KEEP_KINDS, _norm
from ..filestore import read_json
from ..newsclean import wrong_topic
from ..products import products_in
from .icons import icon, industry_icon

E = html.escape
DEAL = {"funding", "acquisition", "ipo"}


def _inr_cr(f):      # Wikidata figure -> ₹ crore (INR) or None
    if f["unit"] == "INR":
        return f["value"] / 1e7
    if f["unit"] == "USD":
        return f["value"] * INR_PER_USD / 1e7
    return None


def fig_text(figs, kind="money") -> str:
    if not figs:
        return ""
    f = figs[-1]
    yr = f" ({f['year']})" if f["year"] else ""
    if kind == "count":
        return f"{f['value']:,.0f}{yr}"
    if f["unit"] == "INR":
        return f"₹{f['value'] / 1e7:,.0f} cr{yr}"
    if f["unit"] == "USD":
        return f"{money(f['value'] / 1e6)}{yr}"
    return f"{f['value']:,.0f} {f['unit']}{yr}"


NOT_COMPANY_TYPES = {"Q163740", "Q79913", "Q7210356", "Q1664720", "Q3918", "Q2385804", "Q31855", "Q1802419", "Q2659904"}
NOT_COMPANY_DESC = re.compile(r"^(branch|non[- ]?profit|ngo|charit|university|college|school|political|trade union|"
                              r"government (department|ministry|agency)|ministry)", re.I)


# a Wikidata match that is a work, place, person or dish ("Indian supernatural multilingual television series")
NOT_COMPANY_KIND = re.compile(r"\b(television series|tv series|web series|soap opera|film|movie|album|song|single|novel|"
                              r"book|video game|village|town|city|district|river|lake|mountain|temple|deity|goddess|god|"
                              r"festival|dish|cuisine|species|genus|plant|actor|actress|singer|politician|cricketer|"
                              r"character|award|stadium|railway station|airport)$", re.I)
INVESTOR_NAME = re.compile(r"\b(capital|ventures?|vc|venture partners|partners|fund|funds|investments?|investors|angels?|"
                           r"angel network|equity|asset management|family office|holdings)\b", re.I)


def not_company(r: dict) -> bool:
    """Wikidata items that came in through a business-like statement but are not companies:
    branches, non-profits, universities, government departments, and works, places and people."""
    desc = (r.get("description") or "").strip()
    return (bool(set(r.get("type", [])) & NOT_COMPANY_TYPES) or bool(NOT_COMPANY_DESC.search(desc))
            or bool(NOT_COMPANY_KIND.search(desc)))


def possessive(k: str) -> str:
    """'kwality wall s' (from Kwality Wall's) -> 'kwality walls', so both spellings are one company."""
    return re.sub(r"\b(\w+) s\b", r"\1s", k)


SHELF_SUFFIX = re.compile(r"\s+(?:ice ?creams?|foods?|food products|products|beverages|cosmetics|naturals|pvt|private)$")


def brand_norm(brand: str) -> str:
    """Shelf brand -> registry key: "Havmor Ice Cream", "HAVMOR" -> "havmor"; "Papacream x Rhea Kapoor" -> "papacream"."""
    k = norm(brand)
    k = re.split(r" x ", k)[0]
    k = re.sub(r"\b(\w+) s\b", r"\1s", k)              # "kwality wall s" -> "kwality walls"
    k2 = SHELF_SUFFIX.sub("", k)
    return k2 if len(k2) >= 3 else k


def display_name(names: Counter) -> str:
    """The most used spelling, preferring one with capitals ("NIC" over "nic"); all-lowercase gets title case."""
    short_caps = lambda n: len(n) <= 4 and n.isupper()             # acronyms: NIC, BRB
    best = max(names.items(), key=lambda x: (x[0] != x[0].lower(), short_caps(x[0]) or not x[0].isupper(),
                                             short_caps(x[0]), x[1]))[0]
    return best if best != best.lower() else best.title()


def compact(k: str) -> str:
    """Spacing-free key, so "milky mist" and "milkymist", "huber and holly" and "huber holly" meet."""
    c = re.sub(r"\b(and|the)\b|\s+", "", k)
    return c[:-1] if c.endswith("s") and len(c) > 5 else c          # "dinshaws" and "dinshaw" meet


def load_shelf() -> dict:
    from ..collectors.shelf import load_all
    return load_all()


NAME_INDUSTRY = [
    ("alcoholic_beverages", r"breweries|brewery|distilleries|spirits|wines|liquors?"),
    ("insurance", r"insurance|assurance"),
    ("banking", r"\bbank\b"),
    ("wealth_broking", r"broking|securities|stock ?brokers|asset management|wealth|share brokers|capital markets?"),
    ("nbfc_lending", r"finance|fincorp|finserv|financial services|microfin|housing fin|credit|leasing|investments? ltd"),
    ("payments", r"payments?\b"),
    ("food_beverage", r"foods?|beverages|dairy|agro|snacks|bakers|biscuits|spices|tea|coffee|sugar|edible oils?|refreshments"),
    ("beauty_personal_care", r"cosmetics|personal care|herbals?|ayurved"),
    ("fashion_apparel", r"fashions?|apparels?|garments|clothing|wear\b|creations"),
    ("footwear", r"footwear|shoes"),
    ("jewellery_accessories", r"jewel|gems|gold|diamonds?|watches|luggage"),
    ("home_kitchen", r"furnish|furniture|appliances|paints|home|kitchen|mattress|plastics? (?:ware|products)"),
    ("consumer_electronics", r"electronics?|electricals?|mobiles?|telecom"),
    ("ecommerce_quick_commerce", r"retail|mart\b|stores|supermarket|e-?commerce|trading"),
    ("travel_hospitality", r"hotels?|resorts?|hospitality|travels?|tours|aviation|airlines?"),
    ("restaurants_food_service", r"restaurants?|foodworks|eateries|caterers"),
    ("education", r"education|learning|academy|edu"),
    ("healthcare_services", r"hospitals?|healthcare|diagnostics?|medicare|clinics?"),
    ("media_entertainment", r"media|entertainment|films|broadcast|studios|music|gaming"),
    ("mobility", r"motors|automobiles?|auto\b|vehicles?|e-?mobility|electric mobility"),
]
_NAME_IND = [(i, re.compile(r"\b(?:" + rx + r")", re.I)) for i, rx in NAME_INDUSTRY]


def name_industry(name: str) -> str:
    """Industry from a listed company's name ("Bikaji Foods International" -> food_beverage), or ""."""
    for iid, rx in _NAME_IND:
        if rx.search(name):
            return iid
    return ""


def load_wiki() -> dict:
    from ..collectors.wiki_companies import load
    return load()


def load_nse() -> dict:
    from ..collectors.nse_list import load
    return load()


def industry_of(texts) -> str:
    from ..collectors.wiki_companies import industry_of as f
    return f([t for t in texts if t])


def load_sharktank() -> dict:
    from ..collectors.sharktank import load
    return load()


def load_fin() -> list:
    from ..collectors.financials import load_all
    return load_all()


class Registry:
    def __init__(self, data, L):
        from ..config import DATA_DIR
        T = data.products
        self.data, self.L = data, L
        wd = {q: r for q, r in load_wd().items() if not not_company(r)}
        lookup = {k: v["id"] for k, v in (read_json(DATA_DIR / "companies" / "lookup.json", {}) or {}).items() if v.get("id")}
        # a short name found by search (air, acc) is kept only if it is the record's own name, not an alias
        lookup = {k: q for k, q in lookup.items() if len(k) > 4 or (q in wd and norm(wd[q]["name"]) == k)}
        by_norm = {}
        for q, r in wd.items():                     # names first, so an alias never takes another company's name
            if norm(r["name"]):
                by_norm.setdefault(norm(r["name"]), q)
        for q, r in wd.items():                     # short aliases (AIR, ACC) collide with other names: skipped
            for n in r.get("aliases", []):
                if len(norm(n)) > 4:
                    by_norm.setdefault(norm(n), q)
        self.cos: dict[str, dict] = {}

        def get(key, name):
            c = self.cos.get(key)
            if c is None:
                c = self.cos[key] = {"key": key, "names": Counter(), "wd": wd.get(key), "segments": Counter(), "articles": [],
                                     "deals": [], "invested": [], "papers": [], "filing": None, "fin": [],
                                     "shelf": defaultdict(list), "owners": Counter(),
                                     "sharktank": [], "st_updates": []}
            c["names"][name] += 1
            return c

        # 1. Wikidata companies in scope: placed in products by their description, type, industry, products
        #    and Wikipedia categories; else in an industry by their industry labels or Wikipedia categories
        wiki = self.wiki = load_wiki()
        for q, r in wd.items():
            lab = r.get("labels", {})
            cats = (wiki.get(q) or {}).get("cats", [])
            text = " ".join([r["description"]] + [lab.get(x, "") for k in ("type", "industry", "products") for x in r.get(k, [])]
                            + [re.sub(r"\b(?:companies|brands|manufacturers) (?:of|in|based in) India\b|\bIndian\b", "", c_) for c_ in cats])
            segs = [t for t in products_in(text) if not wrong_topic(text, T[t])]
            hint = (wiki.get(q) or {}).get("industry") or industry_of([lab.get(x, "") for x in r.get("industry", [])] + [r["description"]])
            if segs or hint:
                c = get(q, r["name"])
                c["segments"].update({t: 1 for t in segs})
                c["wd_segments"] = segs
                c["industry_hint"] = hint
        # 1b. NSE-listed companies: listing facts for known ones; listed consumer/fintech names the others missed
        nse = load_nse()
        by_isin = {r.get("isin"): q for q, r in wd.items() if r.get("isin")}
        for isin, x in nse.items():
            nm = re.sub(r"\s+(?:limited|ltd\.?)$", "", x["name"], flags=re.I)
            k = norm(nm)
            key = by_isin.get(isin) or lookup.get(k) or by_norm.get(k)
            if key and key in self.cos:
                self.cos[key]["nse"] = x
                continue
            segs = [t for t in products_in(nm) if not wrong_topic(nm, T[t])]
            hint = name_industry(nm)
            if key and key in wd and not (segs or hint):
                continue
            if segs or hint:
                c = get(key or "n:" + k, nm)
                c["nse"] = x
                c["segments"].update({t: 1 for t in segs})
                c["industry_hint"] = c.get("industry_hint") or hint
        fit_cache = {}

        def fits(key, inds, k=None) -> bool:
            """A Wikidata record found by name only joins evidence from one of its industries: Garnier packs are not
            the French publisher Garnier Frères, Real juice is not the TV channel, Red Bull cans are not the football
            club. Records placed in step 1 count by their own placement. A record whose industry is unknown passes
            only when its own name (not an alias) is the name found."""
            inds = {i for i in inds if i}
            if not inds or key not in wd:
                return True
            c = self.cos.get(key)
            if c is not None and ("wd_segments" in c or c.get("industry_hint")):
                own = {T[t]["industry"] for t in c.get("wd_segments", [])} | {c.get("industry_hint")}
                if own & inds:
                    return True
            if key not in fit_cache:
                r = wd[key]
                lab = r.get("labels", {})
                text = " ".join([r.get("description", "")] + [lab.get(x, "") for k_ in ("type", "industry", "products") for x in r.get(k_, [])])
                own = {T[t]["industry"] for t in products_in(text)}
                own.add(industry_of([lab.get(x, "") for x in r.get("industry", [])] + [r.get("description", "")]))
                fit_cache[key] = own - {"", None}
            if not fit_cache[key]:                  # a record that says nothing: its own name passes, an alias does not
                return k is None or norm(wd[key]["name"]) in (k, possessive(k))
            return bool(fit_cache[key] & inds)

        # 2. names in Indian business headlines (one per story, copies' names included)
        for a in L.reps:
            if a["event"] not in DEAL | {"launch", "financials", "partnership", "marketing"}:
                continue
            seen = {}
            for copy in [a, *a.get("also", [])]:
                rec = data.names.get(copy["id"])
                for n in (rec or {}).get("names", []):
                    if n.get("kind", "company") not in KEEP_KINDS or _norm(n["name"]) in GENERIC:
                        continue
                    k = norm(n["name"])
                    if not k:
                        continue
                    if n["role"] == "subject" or k not in seen:
                        seen[k] = n
            topics = [t for t in a["all_topics"] if t in T and not wrong_topic(a["title"], T[t])]
            deal = parse(a["title"]) if a["event"] in DEAL else None
            subjects = [n for n in seen.values() if n["role"] == "subject"]
            for k, n in seen.items():
                key = lookup.get(k) or by_norm.get(k) or by_norm.get(possessive(k)) or "n:" + possessive(k)
                if not fits(key, {T[t]["industry"] for t in topics}, k):
                    key = "n:" + possessive(k)
                c = get(key, n["name"])
                c["articles"].append(a)
                c["segments"].update(topics)
                if deal and n["role"] == "subject":
                    c["deals"].append({"a": a, **deal, "investors": list(dict.fromkeys(
                        deal["investors"] + [m["name"] for m in seen.values() if m["role"] == "other"]))})
                elif deal and n["role"] == "other" and a["event"] == "funding" and subjects:
                    c["invested"].append({"a": a, "in": [m["name"] for m in subjects]})
        # 3. filings
        for d in data.extracted:
            k = norm(d["company"])
            key = lookup.get(k) or by_norm.get(k) or "n:" + k
            c = get(key, d["company"])
            c["filing"] = d
            if d.get("industry"):
                c.setdefault("filing_industry", d["industry"])
        key_of = lambda k: lookup.get(k) or by_norm.get(k) or "n:" + k
        by_compact = {}
        for k, q in list(by_norm.items()) + list(lookup.items()):
            by_compact.setdefault(compact(k), q)
        for key in self.cos:
            if key.startswith("n:"):
                by_compact.setdefault(compact(key[2:]), key)

        def shelf_key(k):
            ck = compact(k)
            return lookup.get(k) or by_norm.get(k) or by_compact.setdefault(ck, "n:" + k)
        # 4. brands on Indian shelves (Open Food Facts family): every brand in every mapped product
        for pid, rec in load_shelf().items():
            if pid not in T:
                continue
            for pack in rec.get("packs", []):
                for brand in pack["brands"][:2]:
                    k = brand_norm(brand)
                    if not k or k in GENERIC or len(compact(k)) < 3:
                        continue
                    key = shelf_key(k)
                    if not fits(key, {T[pid]["industry"]}, k):
                        key = "n:" + k
                    c = get(key, brand)
                    c["shelf"][pid].append(pack)
                    c["segments"][pid] += 1
                    if pack.get("owner"):
                        c["owners"][pack["owner"]] += 1
        # 5. Shark Tank India pitches (Wikipedia season pages): ask, implied valuation, deal, sharks
        st = load_sharktank()
        for pitch in st.get("pitches", []):
            k = brand_norm(pitch["brand"])
            if not k or len(compact(k)) < 3:
                continue
            c = get(shelf_key(k), pitch["brand"])
            c["sharktank"].append(pitch)
            text = f'{pitch["brand"]} {pitch["idea"]}'
            c["segments"].update(t for t in products_in(text) if not wrong_topic(text, T[t]))
        for u in st.get("updates", []):
            k = brand_norm(u["brand"])
            if k and len(compact(k)) >= 3:
                get(shelf_key(k), u["brand"])["st_updates"].append(u)
        # 6. results headlines: revenue, profit, loss by fiscal year
        seen_fin = set()
        # results outlets may introduce a new company; a general news headline only adds figures to a known one
        fin_items = [(it, it.get("topics", []), True) for it in load_fin()]
        fin_items += [(a, [t for t in a["all_topics"] if t in T], False) for a in L.reps if a["event"] == "financials"]
        for it, topics, may_add in fin_items:
            if it["id"] in seen_fin:
                continue
            seen_fin.add(it["id"])
            p = fin_parse(it["title"])
            if not p or not p["company"]:
                continue
            k = norm(p["company"])
            if not k or k in GENERIC:
                continue
            key = lookup.get(k) or by_norm.get(k) or by_compact.get(compact(k)) or "n:" + k
            if not may_add and key not in self.cos:
                continue
            c = get(key, p["company"])
            c["fin"].append({**p, "a": it})
            c["segments"].update(t for t in topics if not wrong_topic(it["title"], T[t]))
        # 7. brand directory (compiled list): every brand listed gets a page; owner, offering, type, origin,
        #    channels and the roles it is listed in; its industry is the directory's
        self.directory = load_directory()

        for b in self.directory.get("brands", []) + self.directory.get("mentions", []):
            key = None
            for v in variants(b["name"]):              # join the company the database already has, if any
                k = possessive(norm(v))
                if k and k not in GENERIC and len(compact(k)) >= 3:
                    cands = [lookup.get(k), by_norm.get(k), by_compact.get(compact(k)), "n:" + k if "n:" + k in self.cos else None]
                    key = next((q for q in cands if q and fits(q, {b["industry"]}, k)), None)
                    if key:
                        break
            base = re.sub(r"\s*\([^)]*\)", "", b["name"]).strip()
            k = possessive(norm(base))
            if not key and (not k or k in GENERIC or len(compact(k)) < 3):
                continue
            c = get(key or "n:" + k, base)          # no fitting match: the brand's own entry
            if "role" in b:
                if (b["industry"], b["role"]) not in c.setdefault("dir_roles", []):
                    c["dir_roles"].append((b["industry"], b["role"]))
                c["dir_hint"] = c.get("dir_hint") or b["industry"]
            else:
                c["directory"] = b
            ind = b["industry"]
            text = f'{b["name"]} {b.get("offering", "")} {b["role"].replace("Leading brand in ", "") if "role" in b else ""}'
            segs = [t for t in products_in(text) if T[t]["industry"] == ind and not wrong_topic(text, T[t])]
            c["segments"].update({t: 1 for t in segs if t not in c["segments"]})
        self._merge_variants(fits)
        # names, slugs, primary segment
        used = set()
        for key, c in self.cos.items():
            c["name"] = c["wd"]["name"] if c["wd"] and c["wd"].get("name") else display_name(c["names"])
            base = re.sub(r"[^a-z0-9]+", "-", c["name"].lower()).strip("-")[:50] or "company"
            slug = base if base not in used else f"{base}-{key.replace('n:', '').replace(' ', '-')}"[:70]
            used.add(slug)
            c["slug"] = slug
            c["articles"].sort(key=lambda a: a["published"], reverse=True)
            c["deals"].sort(key=lambda d: d["a"]["published"], reverse=True)
            c["fin"].sort(key=lambda f: f["a"]["published"], reverse=True)
            years = {}
            for f in c["fin"]:                       # newest headline wins for each year and metric
                if f["fy"] and not f["quarter"]:
                    for fig in f["figures"]:
                        if fig.get("inr_cr") is not None and fig["inr_cr"] < 0.05:
                            fig = {k: v for k, v in fig.items() if k not in ("inr_cr", "text")}
                        if len(fig) > 1:
                            years.setdefault(f["fy"], {}).setdefault(fig["metric"], {**fig, "a": f["a"]})
            c["years"] = dict(sorted(years.items(), reverse=True))
            prods = [t for t, _ in c["segments"].most_common() if T[t]["kind"] == "product"]
            cats = [t for t, _ in c["segments"].most_common() if T[t]["kind"] == "category"]
            c["primary"] = (prods or cats or [None])[0]
            c["industry"] = ((c.get("directory") or {}).get("industry")
                             or (T[c["primary"]]["industry"] if c["primary"] else c.get("filing_industry") or c.get("industry_hint"))
                             or c.get("dir_hint")) or None
            # investors are listed in the investor index, not as companies of a segment
            c["investor"] = bool(not c["shelf"] and not c["fin"] and not c["sharktank"] and not c["filing"]
                                 and not c.get("directory") and not c.get("dir_roles")
                                 and (c["invested"] and not c["deals"] or INVESTOR_NAME.search(c["name"]) and not c["wd"]))
            if c["investor"]:
                c["industry"] = None
        self.by_segment = defaultdict(list)
        for c in self.cos.values():
            if c["investor"]:
                continue
            for t in c["segments"]:
                self.by_segment[t].append(c)
                cat = T[t]["category"]
                if T[t]["kind"] == "product" and c not in self.by_segment[cat]:
                    self.by_segment[cat].append(c)
        self.by_industry = defaultdict(list)
        for c in self.cos.values():
            if c["industry"]:
                self.by_industry[c["industry"]].append(c)
        self._papers()

    def _merge_variants(self, fits=lambda key, inds, k=None: True):
        """One company per spelling family: "n:" entries whose spacing-free key equals another entry's
        (Kwality Wall's / Kwality Walls, Milky Mist / Milkymist) join it; a Wikidata record wins."""
        T = self.data.products
        groups = defaultdict(list)
        for key in self.cos:
            base = key[2:] if key.startswith("n:") else norm(self.cos[key]["wd"]["name"]) if self.cos[key]["wd"] else key
            groups[compact(possessive(base))].append(key)
        for keys in groups.values():
            if len(keys) < 2:
                continue
            keys.sort(key=lambda k: (k.startswith("n:"), -sum(self.cos[k]["names"].values())))
            head = self.cos[keys[0]]
            for k in keys[1:]:
                if not k.startswith("n:"):
                    continue                                    # two Wikidata records stay apart
                c = self.cos[k]
                if not fits(keys[0], {T[t]["industry"] for t in c["segments"]} | {(c.get("directory") or {}).get("industry")}):
                    continue                                    # Real juice stays apart from the Real TV channel
                self.cos.pop(k)
                for f in ("names", "segments", "owners"):
                    head[f].update(c[f])
                for f in ("articles", "deals", "invested", "fin", "sharktank", "st_updates"):
                    head[f] += [x for x in c[f] if x not in head[f]]
                for pid, packs in c["shelf"].items():
                    head["shelf"][pid] += packs
                head["filing"] = head["filing"] or c["filing"]
                head["dir_roles"] = head.get("dir_roles", []) + [x for x in c.get("dir_roles", []) if x not in head.get("dir_roles", [])]
                for f in ("filing_industry", "industry_hint", "directory", "dir_hint"):
                    if c.get(f) and not head.get(f):
                        head[f] = c[f]

    def _papers(self):
        """Research papers that name a company (multi-word names anywhere; one-word names only in papers
        about one of the company's segments, so 'Apple' or 'Boat' in a paper about fruit is not counted)."""
        index = defaultdict(set)
        papers = self.data.papers
        for pid, p in papers.items():
            for w in set(re.findall(r"[a-z0-9]+", (p["title"] + " " + (p.get("abstract") or "")).lower())):
                index[w].add(pid)
        for c in self.cos.values():
            names = {c["name"], *((c["wd"] or {}).get("aliases", [])[:4])}
            hits = set()
            for n in names:
                words = re.findall(r"[a-z0-9]+", n.lower())
                if not words or len(n) < 4 or _norm(n) in GENERIC:
                    continue
                cand = set.intersection(*(index.get(w, set()) for w in words))
                if not cand:
                    continue
                rx = re.compile(rf"(?<![\w]){re.escape(n)}(?![\w])")       # case-sensitive: a name, not a word
                for pid in cand:
                    p = papers[pid]
                    if not rx.search(p["title"] + " " + (p.get("abstract") or "")):
                        continue
                    if len(words) == 1 and not (set(self.L.paper_topics.get(pid, [])) & set(c["segments"])):
                        continue
                    hits.add(pid)
            c["papers"] = sorted((papers[i] for i in hits), key=lambda p: -p["cited_by"])

    # ---------------------------------------------------------------- numbers for tables
    def cached(self, key, fn):
        if not hasattr(self, "_cache"):
            self._cache = {}
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]

    def stats(self, c, year_ago):
        if "_stats" not in c:
            c["_stats"] = self._stats(c, year_ago)
        return c["_stats"]

    def _stats(self, c, year_ago):
        arts12 = [a for a in c["articles"] if a["published"] >= year_ago]
        deals12 = [d for d in c["deals"] if d["a"]["published"] >= year_ago]
        w = c["wd"] or {}
        listed = bool(w.get("exchange")) or bool(w.get("tickers")) or bool(c.get("nse"))
        parent = [w["labels"].get(q, "") for q in w.get("parent", []) + w.get("owners", [])] if w else []
        return {"stories": len(arts12), "deals": len(deals12),
                "raised": sum(d["usd_m"] or 0 for d in deals12 if d["a"]["event"] == "funding"),
                "last_deal": c["deals"][0]["a"]["published"][:10] if c["deals"] else "",
                "founded": w.get("founded", ""), "hq": ", ".join(w["labels"].get(q, "") for q in w.get("hq", [])[:1]) if w else "",
                "status": "Listed" if listed else ("Part of " + parent[0] if parent and parent[0] else ("Private" if w else "")),
                "employees": (w.get("employees") or [{}])[-1].get("value") if w.get("employees") else None,
                "revenue_cr": _inr_cr(w["revenue"][-1]) if w.get("revenue") and _inr_cr(w["revenue"][-1]) else None,
                "revenue_year": w["revenue"][-1].get("year", "") if w.get("revenue") else "",
                **self.latest(c), "packs": sum(len(v) for v in c["shelf"].values()),
                "raised_all": sum(d["usd_m"] or 0 for d in c["deals"] if d["a"]["event"] == "funding"),
                "rounds": sum(1 for d in c["deals"] if d["a"]["event"] == "funding"),
                **self.valuation(c), "segments_n": len(c["segments"]), "sharktank": bool(c["sharktank"]),
                "nse": (c.get("nse") or {}).get("symbol", "")}

    @staticmethod
    def valuation(c) -> dict:
        """Latest valuation stated anywhere: a funding headline (US$) or a Shark Tank deal (implied, ₹)."""
        best = None
        for d in c["deals"]:
            if d.get("valuation_usd_m"):
                best = max(best or ("", 0, "", ""), (d["a"]["published"][:10], d["valuation_usd_m"] * INR_PER_USD / 10, "headline", d["a"]["link"]))
        for p in c["sharktank"]:
            v = p.get("deal_val_cr") or None
            if v:
                best = max(best or ("", 0, "", ""), (f"Shark Tank S{p['season']}", v, "Shark Tank deal, implied", ""))
        return {"val_cr": best[1] if best else None, "val_when": best[0] if best else "", "val_src": best[2] if best else ""}

    @staticmethod
    def latest(c) -> dict:
        """Latest fiscal year's revenue and profit/loss from results headlines."""
        out = {"fin_fy": "", "fin_rev": None, "fin_growth": None, "fin_pl": None}
        for fy, m in c.get("years", {}).items():
            if out["fin_rev"] is None and m.get("revenue", {}).get("inr_cr") is not None:
                out.update(fin_fy=fy, fin_rev=m["revenue"]["inr_cr"], fin_growth=m["revenue"].get("growth"))
            if out["fin_pl"] is None:
                if m.get("profit", {}).get("inr_cr") is not None:
                    out["fin_pl"] = (fy, m["profit"]["inr_cr"])
                elif m.get("loss", {}).get("inr_cr") is not None:
                    out["fin_pl"] = (fy, -m["loss"]["inr_cr"])
        return out


# -------------------------------------------------------------------- rendering

def _seg_links(c, T, root, n=3):
    return ", ".join(f'<a href="{root}product/{t}.html">{E(T[t]["name"])}</a>' for t, _ in c["segments"].most_common(n))


def blurb(c) -> str:
    """One line on what the company is: Wikidata's description, else its Shark Tank idea, else a pack on the shelf."""
    if (c["wd"] or {}).get("description"):
        return c["wd"]["description"]
    if c["sharktank"]:
        return c["sharktank"][-1]["idea"] + " · Shark Tank India"
    for packs in c["shelf"].values():
        if packs and packs[0]["name"]:
            return "e.g. " + packs[0]["name"]
    return ""


def n12(c, year_ago) -> int:
    if "_n12" not in c:
        c["_n12"] = sum(1 for a in c["articles"] if a["published"] >= year_ago)
    return c["_n12"]


def prominence(c, year_ago) -> float:
    """Order for company tables: news attention, then reported financials, shelf presence and a Wikidata record."""
    if "_prom" in c:
        return c["_prom"]
    c["_prom"] = (5 * sum(1 for a in c["articles"] if a["published"] >= year_ago) + 20 * bool(c.get("years"))
            + min(sum(len(v) for v in c["shelf"].values()), 40) + 3 * bool(c["wd"]) + 8 * bool(c["sharktank"]))
    return c["_prom"]


def cr(v) -> str:
    return f"₹{v:,.0f} cr" if abs(v) >= 10 else f"₹{v:,.1f} cr"


def rev_cell(s) -> str:
    """Revenue: the latest fiscal year from results headlines, else Wikidata's latest figure."""
    if s["fin_rev"] is not None:
        g = f' · {s["fin_growth"]:+.0f}%' if s["fin_growth"] is not None else ""
        return f'<td class="num" data-v="{s["fin_rev"]:.1f}">{cr(s["fin_rev"])}<div class="pm">{E(s["fin_fy"])}{g}</div></td>'
    if s["revenue_cr"]:
        return (f'<td class="num" data-v="{s["revenue_cr"]:.1f}">{cr(s["revenue_cr"])}'
                f'<div class="pm">{E(s["revenue_year"])} · Wikidata</div></td>')
    return '<td class="num" data-v="0"></td>'


def pl_cell(s) -> str:
    if not s["fin_pl"]:
        return '<td class="num" data-v="0"></td>'
    fy, v = s["fin_pl"]
    word = "profit" if v >= 0 else "loss"
    return (f'<td class="num" data-v="{v:.1f}"><span class="{"up" if v >= 0 else "down"}">{"" if v >= 0 else "−"}{cr(abs(v))}</span>'
            f'<div class="pm">{E(fy)} {word}</div></td>')


def table(b, R: Registry, cos, root="../", year_ago="", limit=None, tid="ct", industry_col=False) -> str:
    T = R.data.products
    rows = []
    cos = sorted(cos, key=lambda c: (-prominence(c, year_ago), c["name"]))
    if limit:
        cos = cos[:limit]
    for c in cos[:limit] if limit else cos:
        s = R.stats(c, year_ago)
        desc = blurb(c)
        ind = R.data.industries.get(c["industry"] or "", {}).get("name", "")
        st = "listed" if s["status"] == "Listed" else "sub" if s["status"].startswith("Part of") else "private"
        pl = s["fin_pl"][1] if s["fin_pl"] else ""
        attrs = (f'data-ind="{E(c["industry"] or "")}" data-st="{st}" data-fy="{E(s["founded"] or "")}" '
                 f'data-rev="{s["fin_rev"] if s["fin_rev"] is not None else (s["revenue_cr"] or "")}" data-pl="{pl}" '
                 f'data-val="{s["val_cr"] or ""}" data-raised="{s["raised"] or ""}" data-rall="{s["raised_all"] or ""}" '
                 f'data-shark="{1 if c["sharktank"] else ""}" data-packs="{s["packs"] or ""}" data-fin="{1 if c.get("years") else ""}" '
                 f'data-news="{s["stories"] or ""}" data-wd="{1 if c["wd"] else ""}" data-nse="{E(s["nse"])}" '
                 f'data-emp="{s["employees"] or ""}" data-hq="{E(s["hq"])}" '
                 f'data-dir="{1 if c.get("directory") or c.get("dir_roles") else ""}"')
        rows.append(
            f'<tr {attrs}><td><a href="{root}co/{c["slug"]}.html"><b>{E(c["name"])}</b></a>'
            f'<div class="pm">{E(desc[:90])}</div></td>'
            + (f'<td class="left">{E(ind)}</td>' if industry_col else "")
            + f'<td class="left">{_seg_links(c, T, root, 2)}</td>'
            f'<td class="num" data-v="{E(s["founded"] or "0")}">{E(s["founded"])}</td>'
            f'<td class="left">{E(s["hq"])}</td><td class="left">{E(s["status"])}</td>'
            + rev_cell(s) + pl_cell(s) +
            f'<td class="num" data-v="{s["packs"]}">{s["packs"] or ""}</td>'
            f'<td class="num" data-v="{s["employees"] or 0:.0f}">{f"{s["employees"]:,.0f}" if s["employees"] else ""}</td>'
            f'<td class="num" data-v="{s["stories"]}">{s["stories"] or ""}</td>'
            f'<td class="num" data-v="{s["raised"]:.3f}">{money(s["raised"]) if s["raised"] else ""}</td>'
            f'<td class="num" data-v="{s["val_cr"] or 0:.1f}">{cr(s["val_cr"]) if s["val_cr"] else ""}</td>'
            f'<td class="num" data-v="{E(s["last_deal"])}">{E(s["last_deal"])}</td></tr>')
    head = ('<thead><tr><th data-sort="t">Company</th>' + ('<th data-sort="t">Industry</th>' if industry_col else "")
            + '<th data-sort="t">Segments</th><th class="num" data-sort="n">Founded</th><th data-sort="t">HQ</th>'
            '<th data-sort="t">Status</th><th class="num" data-sort="n">Revenue</th><th class="num" data-sort="n">Profit / loss</th>'
            '<th class="num" data-sort="n" title="Packs listed in Open Food Facts and sister databases">Packs</th>'
            '<th class="num" data-sort="n">Employees</th>'
            '<th class="num" data-sort="n">News, 12m</th><th class="num" data-sort="n">Raised, 12m</th>'
            '<th class="num" data-sort="n" title="Latest stated or implied valuation">Valuation</th>'
            '<th class="num" data-sort="n">Last deal</th></tr></thead>')
    return f'<div class="scroll"><table class="data left sortable screener">{head}<tbody id="{tid}">{"".join(rows)}</tbody></table></div>'


def segment_section(b, R: Registry, t, year_ago) -> str:
    cos = R.by_segment.get(t, [])
    if not cos:
        return ""
    from .research import section
    n_wd = sum(1 for c in cos if c["wd"])
    return section("companies", f"Companies operating here ({len(cos)})",
                   f'<div class="filters"><input class="lf" data-for="ct" type="search" placeholder="Filter companies"></div>'
                   + table(b, R, cos, "../", year_ago),
                   f"Every company found in this segment: {n_wd} from Wikidata's records of Indian businesses, the rest named "
                   "in Indian business news, or found on Indian shelves (packs in Open Food Facts and its sister databases). "
                   "Revenue and profit or loss are the latest fiscal year reported in results headlines (else Wikidata's "
                   "latest figure); packs counts products listed, not sales; raised is the sum of amounts "
                   f"stated in funding headlines (approximate, ₹{INR_PER_USD:.0f}/$). Click a column to sort.")


def deals_rows(deals, root, T, with_company=False, R=None):
    rows = []
    for d in deals:
        a = d["a"]
        who = ""
        if with_company:
            who = f'<td>{E(d.get("company", ""))}</td>'
        rows.append(f'<tr><td class="num">{E(a["published"][:10])}</td>{who}<td class="left"><span class="tag ev-{E(a["event"])}">'
                    f'{E(EVENT_NAMES.get(a["event"], a["event"]))}</span>{E(d["round"])}</td>'
                    f'<td class="num">{E(money(d["usd_m"]))}<div class="pm">{E(d["amount_text"])}</div></td>'
                    f'<td class="num">{E(money(d["valuation_usd_m"]))}</td><td class="left">{E(", ".join(d["investors"]))}</td>'
                    f'<td class="left"><a href="{E(a["link"])}" target="_blank" rel="noopener">{E(a["title"][:110])}</a>'
                    f'<div class="pm">{E(a["source"])}</div></td></tr>')
    return ('<div class="scroll"><table class="data left"><thead><tr><th class="num">Date</th>'
            + ("<th>Company</th>" if with_company else "")
            + '<th>Type</th><th class="num">Amount</th><th class="num">Valuation</th><th>Investors</th><th>Headline</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


FIN_NOTE = ("Read by fixed rules from results headlines (Entrackr, Inc42, Moneycontrol, ET and others report companies' "
            "filings with the Ministry of Corporate Affairs and stock exchanges). Each figure links to the headline it comes "
            "from; ₹ crore, US$ at ₹85/$. Fiscal years end in March (FY26 = Apr 2025 to Mar 2026). Check the filing before "
            "relying on a number.")
METRIC_NAMES = {"revenue": "Revenue", "profit": "Profit", "loss": "Loss", "ebitda": "EBITDA", "gmv": "GMV", "arr": "ARR"}


def _src(a, text) -> str:
    return (f'<a href="{E(a["link"])}" target="_blank" rel="noopener" title="{E(a["title"])} · {E(a["source"])}, '
            f'{E(a["published"][:10])}">{text}</a>')


def _fig(f) -> str:
    v = cr(f["inr_cr"]) if f.get("inr_cr") is not None else ""
    g = f'{f["growth"]:+.0f}%' if f.get("growth") is not None else ""
    d = f.get("direction", "")
    return " · ".join(x for x in (v, g, d) if x)


def fin_table(b, c) -> str:
    years = c.get("years", {})
    out = ""
    if years:
        cols = [m for m in METRIC_NAMES if any(m in y for y in years.values())]
        rows = "".join(f'<tr><td><b>{E(fy)}</b></td>' + "".join(
            f'<td class="num">{_src(y[m]["a"], E(_fig(y[m])))}</td>' if m in y else '<td></td>' for m in cols) + '</tr>'
            for fy, y in years.items())
        out += ('<div class="scroll"><table class="data left"><thead><tr><th>Year</th>'
                + "".join(f'<th class="num">{METRIC_NAMES[m]}</th>' for m in cols) + f'</tr></thead><tbody>{rows}</tbody></table></div>')
        rev = sorted((fy, y["revenue"]["inr_cr"]) for fy, y in years.items() if y.get("revenue", {}).get("inr_cr") is not None)
        pl = sorted((fy, y["profit"]["inr_cr"] if y.get("profit", {}).get("inr_cr") is not None else -y["loss"]["inr_cr"])
                    for fy, y in years.items()
                    if y.get("profit", {}).get("inr_cr") is not None or y.get("loss", {}).get("inr_cr") is not None)
        charts = []
        if len(rev) >= 2:
            charts.append(b.bar_chart(rev, lambda x, short=False: cr(x), "Revenue by fiscal year", "₹ crore, from results headlines"))
        if len(pl) >= 2:
            charts.append(b.bar_chart(pl, lambda x, short=False: ("−" if x < 0 else "") + cr(abs(x)),
                                      "Profit (+) or loss (−) by fiscal year", "₹ crore, from results headlines"))
        if charts:
            out += f'<div class="charts">{"".join(charts)}</div>'
    heads = "".join(f'<li>{_src(f["a"], E(f["a"]["title"]))}<div class="pm">{E(f["a"]["published"][:10])} · {E(f["a"]["source"])}'
                    f'{" · " + E(f["quarter"]) if f["quarter"] else ""}</div></li>' for f in c["fin"][:20])
    if heads:
        out += f'<h3>Results headlines ({len(c["fin"])})</h3><ul class="news">{heads}</ul>'
    return out


def shelf_html(c, T) -> str:
    from ..collectors.shelf import HOST
    parts = []
    for pid, packs in sorted(c["shelf"].items(), key=lambda x: -len(x[1])):
        rows = "".join(
            f'<tr><td><a href="https://{HOST.get(p["db"], HOST["food"])}/product/{E(p["code"])}" target="_blank" rel="noopener">'
            f'{E(p["name"] or "(unnamed pack)")}</a></td><td>{E(", ".join(p["brands"]))}</td><td>{E(p["quantity"])}</td>'
            f'<td>{E(", ".join(l.replace("-", " ") for l in p["labels"][:3]))}</td></tr>' for p in packs[:40])
        more = f'<p class="small muted">and {len(packs) - 40} more</p>' if len(packs) > 40 else ""
        parts.append(f'<h3><a href="../product/{pid}.html">{E(T[pid]["name"])}</a> · {len(packs)} packs</h3>'
                     f'<div class="scroll"><table class="data left"><thead><tr><th>Pack</th><th>Brand</th><th>Size</th>'
                     f'<th>Labels</th></tr></thead><tbody>{rows}</tbody></table></div>{more}')
    owners = c["owners"].most_common(3)
    lead = (f'<p>Brand owner printed on packs: {E(", ".join(o for o, _ in owners))}.</p>' if owners else "")
    return lead + "".join(parts)


def sharktank_html(c) -> str:
    rows = "".join(
        f'<tr><td>Season {E(p["season"])}</td><td>{E(p["idea"])}</td><td>{E(p["ask"])}'
        f'{f"<div class=pm>implies ₹{p["ask_val_cr"]:,.1f} cr valuation</div>" if p["ask_val_cr"] else ""}</td>'
        f'<td>{E(p["deal"] or "No deal")}{f"<div class=pm>implies ₹{p["deal_val_cr"]:,.1f} cr valuation</div>" if p["deal_val_cr"] else ""}</td>'
        f'<td>{E(", ".join(p["sharks"]))}</td></tr>' for p in c["sharktank"])
    out = ('<div class="scroll"><table class="data left"><thead><tr><th>Season</th><th>Pitch</th><th>Ask</th><th>Deal</th>'
           f'<th>Sharks</th></tr></thead><tbody>{rows}</tbody></table></div>') if rows else ""
    if c["st_updates"]:
        out += "<h3>When it came back</h3><ul class=news>" + "".join(
            f'<li>Season {E(u["season"])}: before, {E(u["before"])}; after, {E(u["after"])}'
            f'<div class="pm">first pitch {E(u["previous"])}</div></li>' for u in c["st_updates"]) + "</ul>"
    return out


def insights(R, c, s, year_ago) -> list[str]:
    """Plain sentences from the company's figures, newest first; HTML with source links."""
    T = R.data.products
    out = []
    years = c.get("years", {})
    if s["fin_rev"] is not None:
        f = years[s["fin_fy"]]["revenue"]
        g = f.get("growth")
        if g is None:
            prev = [y["revenue"]["inr_cr"] for fy, y in years.items() if fy < s["fin_fy"] and y.get("revenue", {}).get("inr_cr")]
            if prev:
                g = (f["inr_cr"] / prev[0] - 1) * 100
        out.append(f'Revenue of {_src(f["a"], cr(f["inr_cr"]))} in {E(s["fin_fy"])}'
                   + (f', {"up" if g >= 0 else "down"} {abs(g):.0f}% on the year before' if g is not None else "") + ".")
    if s["fin_pl"]:
        fy, v = s["fin_pl"]
        f = years[fy]["profit" if v >= 0 else "loss"]
        d = f.get("direction", "")
        out.append(("Profit" if v >= 0 else "Loss") + f' of {_src(f["a"], cr(abs(v)))} in {E(fy)}' + (f" ({E(d)})" if d else "") + ".")
    p = c["primary"]
    if p and s["fin_rev"] is not None:
        peers = R.cached(("rev", p), lambda: sorted([(o, v) for o, v in ((o, R.latest(o)["fin_rev"]) for o in R.by_segment.get(p, []))
                                                     if v is not None], key=lambda x: -x[1]))
        if len(peers) >= 3:
            rank = next(i for i, (o, _) in enumerate(peers, 1) if o is c)
            top = ", ".join(f'<a href="{E(o["slug"])}.html">{E(o["name"])}</a> ({cr(v)})' for o, v in peers[:3] if o is not c)
            out.append(f'Ranks #{rank} by reported revenue among {len(peers)} companies in {E(T[p]["name"])} with figures'
                       + (f"; the largest: {top}." if top else "."))
    deals12 = [d for d in c["deals"] if d["a"]["published"] >= year_ago and d["a"]["event"] == "funding"]
    if deals12:
        d = deals12[0]
        tot = sum(x["usd_m"] or 0 for x in deals12)
        out.append(f'Raised {len(deals12)} round{"s" if len(deals12) > 1 else ""} in the last 12 months'
                   + (f' (about {money(tot)} stated)' if tot else "") + f'; latest {_src(d["a"], E(d["round"] or "round"))}'
                   + (f' of {E(money(d["usd_m"]))}' if d["usd_m"] else "") + (f' led by or with {E(", ".join(d["investors"][:3]))}' if d["investors"] else "")
                   + f' on {E(d["a"]["published"][:10])}.')
    elif c["deals"]:
        d = c["deals"][0]
        out.append(f'Last deal in the news: {_src(d["a"], E(EVENT_NAMES.get(d["a"]["event"], d["a"]["event"])))} on {E(d["a"]["published"][:10])}.')
    for pch in c["sharktank"][-1:]:
        t = (f'Pitched on Shark Tank India season {E(pch["season"])}: asked {E(pch["ask"])}'
             + (f' (₹{pch["ask_val_cr"]:,.1f} cr implied valuation)' if pch["ask_val_cr"] else ""))
        if pch["deal_cr"]:
            t += (f'; closed {E(pch["deal"])}' + (f' (₹{pch["deal_val_cr"]:,.1f} cr)' if pch["deal_val_cr"] else "")
                  + (f' with {E(", ".join(pch["sharks"]))}' if pch["sharks"] else ""))
        else:
            t += "; no deal on air"
        out.append(t + ".")
    if s["packs"]:
        segs = sorted(c["shelf"].items(), key=lambda x: -len(x[1]))
        out.append(f'{s["packs"]:,} packs listed on Indian shelves, in ' + ", ".join(
            f'<a href="../product/{t}.html">{E(T[t]["name"])}</a> ({len(v)})' for t, v in segs[:4]) + ".")
    six = (datetime.now(timezone.utc) - timedelta(days=182)).isoformat()
    now6 = sum(1 for a in c["articles"] if a["published"] >= six)
    prev6 = sum(1 for a in c["articles"] if year_ago <= a["published"] < six)
    if now6 + prev6 >= 4:
        trend = ("rising" if now6 > prev6 * 1.3 else "falling" if now6 < prev6 * 0.7 else "steady")
        out.append(f"News attention is {trend}: {now6} Indian business stories in the last 6 months against {prev6} in the 6 before.")
    if p:
        ranked = R.cached(("news", p), lambda: {id(o): i for i, o in enumerate(
            sorted(R.by_segment.get(p, []), key=lambda o: -n12(o, year_ago)), 1)})
        if n12(c, year_ago) and len(ranked) >= 3 and id(c) in ranked:
            out.append(f'#{ranked[id(c)]} of {len(ranked)} companies in {E(T[p]["name"])} by news attention over 12 months.')
    bits = [x for x in (f'founded {E(s["founded"])}' if s["founded"] else "", f'based in {E(s["hq"])}' if s["hq"] else "",
                        E(s["status"].lower()) if s["status"] else "") if x]
    if bits:
        out.append(bits[0][0].upper() + "; ".join(bits)[1:] + ".")
    if c["papers"]:
        out.append(f'Named in {len(c["papers"])} research paper{"s" if len(c["papers"]) > 1 else ""} in the database.')
    return out


def key_strip(c, s, w) -> str:
    """The quote-screen strip: every headline number in one grid, blank where unknown."""
    rev = (f'{cr(s["fin_rev"])}', s["fin_fy"]) if s["fin_rev"] is not None else \
          ((cr(s["revenue_cr"]), f'{s["revenue_year"]} · Wikidata') if s["revenue_cr"] else ("—", ""))
    pl = ((("−" if s["fin_pl"][1] < 0 else "+") + cr(abs(s["fin_pl"][1])), f'{"profit" if s["fin_pl"][1] >= 0 else "loss"} · {s["fin_pl"][0]}')
          if s["fin_pl"] else ("—", ""))
    cells = [
        ("Status", s["status"] or "—", (f'NSE{" SME" if c["nse"]["board"] == "sme" else ""} {c["nse"]["symbol"]}' if c.get("nse") else "")),
        ("Founded", s["founded"] or "—", ""), ("Headquarters", s["hq"] or "—", ""),
        ("Revenue", rev[0], rev[1]), ("Profit / loss", pl[0], pl[1]),
        ("Growth", f'{s["fin_growth"]:+.0f}%' if s["fin_growth"] is not None else "—", s["fin_fy"] if s["fin_growth"] is not None else ""),
        ("Valuation", cr(s["val_cr"]) if s["val_cr"] else "—", f'{s["val_src"]} · {s["val_when"]}' if s["val_cr"] else ""),
        ("Raised, 12m", money(s["raised"]) if s["raised"] else "—", f'{s["deals"]} deals' if s["deals"] else ""),
        ("Raised, all", money(s["raised_all"]) if s["raised_all"] else "—", f'{s["rounds"]} rounds in the news' if s["rounds"] else ""),
        ("Employees", f'{s["employees"]:,.0f}' if s["employees"] else "—", "Wikidata" if s["employees"] else ""),
        ("Packs on shelf", f'{s["packs"]:,}' if s["packs"] else "—", ""),
        ("News, 12m", str(s["stories"]) if s["stories"] else "—", f'{len(c["articles"])} all time' if c["articles"] else ""),
    ]
    return '<dl class="kstrip">' + "".join(f'<div><dt>{E(k)}</dt><dd>{E(v)}</dd><span>{E(n)}</span></div>' for k, v, n in cells) + '</dl>'


TABS = [("overview", "Overview", ("summary", "profile", "directory", "data")), ("financials", "Financials", ("financials",)),
        ("funding", "Funding & deals", ("deals", "investments", "sharktank")), ("products", "Products", ("shelf",)),
        ("peers", "Peers", ("data_peers", "competitors")), ("news", "News", ("now",)), ("research", "Research", ("research",))]


def directory_html(c, data) -> str:
    """Owner, offering, type, origin and channels from the brand directory, and the lists it appears in."""
    d = c.get("directory") or {}
    ind = lambda i: data.industries.get(i, {}).get("name", "")
    rows = [("Owner / group", d.get("parent", "")), ("Industry", ind(d.get("industry", ""))),
            ("What it offers", d.get("offering", "")), ("Type", d.get("type", "")), ("Origin", d.get("origin", "")),
            ("Sales channels", d.get("channels", ""))]
    html_ = "".join(f'<tr><th>{E(k)}</th><td>{E(v)}</td></tr>' for k, v in rows if v)
    roles = c.get("dir_roles", [])
    if roles:
        html_ += ('<tr><th>Listed as</th><td><ul class="plain">'
                  + "".join(f'<li>{E(r)}{" · " + E(ind(i)) if ind(i) else ""}</li>' for i, r in roles[:12]) + '</ul></td></tr>')
    return f'<div class="scroll"><table class="data facts">{html_}</table></div>' if html_ else ""


def tabbed(parts: list[str]) -> str:
    """Group the page's sections into tabs (all sections stay in the page; without scripts they show in order)."""
    by_id = {p[len('<section id="'):].split('"')[0]: p for p in parts}
    bar, panels = [], []
    for tid, name, ids in TABS:
        secs = [by_id[i] for i in ids if i in by_id]
        if not secs:
            continue
        bar.append(f'<a href="#t-{tid}" data-tab="{tid}">{E(name)}</a>')
        panels.append(f'<div class="tabpanel" id="t-{tid}" data-tab="{tid}">{"".join(secs)}</div>')
    return f'<nav class="tabs" role="tablist">{"".join(bar)}</nav><div class="tabpanels">{"".join(panels)}</div>'


def company_page(b, R: Registry, c, updated, year_ago) -> str:
    from .research import news_list, paper_item, section
    data, T = R.data, R.data.products
    w = c["wd"] or {}
    lab = w.get("labels", {})
    L = lambda k, n=6: ", ".join(lab.get(q, q) for q in w.get(k, [])[:n])
    s = R.stats(c, year_ago)
    ind = data.industries.get(c["industry"] or "", {}).get("name", "")
    head = (f'<p class="crumb"><a href="../companies.html">Companies</a>'
            + (f' / <a href="../industry/{E(c["industry"])}.html">{E(ind)}</a>' if ind else "")
            + (f' / <a href="../product/{c["primary"]}.html">{E(T[c["primary"]]["name"])}</a>' if c["primary"] else "") + '</p>'
            f'<div class="page-head">{industry_icon(c["industry"] or "other", "xl")}<div><h1>{E(c["name"])}</h1>'
            f'<div class="badges">{"".join(f"<span class=tag>{E(x)}</span>" for x in [s["status"], *(["Defunct"] if w.get("dissolved") else [])] if x)}'
            f'{"".join(f"<span class=tag>{E(t)}</span>" for t in w.get("tickers", [])[:2])}'
            + (f'<span class="tag">NSE{" SME" if c["nse"]["board"] == "sme" else ""}: {E(c["nse"]["symbol"])}</span>' if c.get("nse") else "")
            + '</div></div>' + watch_button("c:" + c["slug"], c["name"], "co/" + c["slug"] + ".html") + '</div>'
            + (f'<p class="lede">{E(w["description"][:1].upper() + w["description"][1:])}.</p>' if w.get("description") else ""))
    figs = key_strip(c, s, w)
    facts = [("What it is", L("type", 4)), ("Industry", L("industry")), ("Products", L("products", 10)),
             ("Founders", L("founders")), ("Chief executive", L("ceo", 2)), ("Parent / owners", ", ".join(x for x in [L("parent"), L("owners")] if x)),
             ("Subsidiaries", L("subsidiaries", 12)), ("Listed on", L("exchange")), ("Ticker", ", ".join(w.get("tickers", []))),
             ("ISIN", w.get("isin", "")), ("LEI", w.get("lei", "")),
             ("Net profit", fig_text(w.get("net_profit"))), ("Total assets", fig_text(w.get("assets"))),
             ("Market value", fig_text(w.get("market_cap"))),
             ("NSE listing", (f'{c["nse"]["symbol"]} ({"SME platform" if c["nse"]["board"] == "sme" else "main board"}), '
                              f'listed {c["nse"]["listed"]}') if c.get("nse") else ""),
             ("Brand owner on packs", ", ".join(o for o, _ in c["owners"].most_common(2))),
             ("Shark Tank India", "; ".join(f'season {p["season"]}: {p["deal"] or "no deal"}' for p in c["sharktank"])),
             ("Wikipedia categories", ", ".join((R.wiki.get(c["key"]) or {}).get("cats", [])[:6]))]
    links = []
    if w.get("website"):
        links.append(f'<a href="{E(w["website"])}" target="_blank" rel="noopener">Website</a>')
    if w.get("wiki"):
        links.append(f'<a href="https://en.wikipedia.org/wiki/{E(w["wiki"].replace(" ", "_"))}" target="_blank" rel="noopener">Wikipedia</a>')
    if w:
        links.append(f'<a href="https://www.wikidata.org/wiki/{E(w["id"])}" target="_blank" rel="noopener">Wikidata record</a>')
    if c["filing"]:
        links.append(f'<a href="../company/{E(c["filing"]["slug"])}.html">IPO filing analysis</a>')
    rows = "".join(f'<tr><th>{E(k)}</th><td>{E(v)}</td></tr>' for k, v in facts if v)
    segs = "".join(f'<a class="tag" href="../product/{t}.html">{E(T[t]["name"])}</a>' for t, _ in c["segments"].most_common(12))
    parts = []
    ins = insights(R, c, s, year_ago)
    if ins:
        parts.append(section("summary", "Key insights", '<ul class="insights">' + "".join(f"<li>{x}</li>" for x in ins) + "</ul>",
                             "Written by fixed rules from the figures below; every number links to its source."))
    if c.get("years") or c["fin"]:
        parts.append(section("financials", "Financials", fin_table(b, c), FIN_NOTE))
    parts += [section("profile", "Profile",
                     (f'<div class="scroll"><table class="data facts">{rows}</table></div>' if rows else
                      '<p class="muted">No structured record in Wikidata yet; this company is known from the news, results headlines, '
                      'shelf listings or the brand directory.</p>')
                     + (f'<h3>Segments</h3><p>{segs}</p>' if segs else "")
                     + (f'<p class="small">{" · ".join(links)}</p>' if links else ""),
                     "From Wikidata (open data, figures with the year they refer to) and the database's own news and filings.")]
    dsec = directory_html(c, data)
    if dsec:
        parts.append(section("directory", "In the brand directory", dsec,
                             "From a compiled directory of Indian companies and brands by industry (owner, offering, type, "
                             "origin, sales channels). Descriptive only: check ownership against filings before relying on it."))
    # charts
    charts = []
    months = Counter(a["published"][:7] for a in c["articles"])
    if len(months) >= 2:
        ms = sorted(months)[-24:]
        charts.append(b.bar_chart([(m[2:4] + "/" + m[5:], months[m]) for m in ms], lambda x, short=False: f"{x:,.0f}",
                                  "Indian news stories per month", "one per story; coverage grows daily"))
    for k, title, unit in (("revenue", "Revenue by year", "money"), ("employees", "Employees by year", "count")):
        pts = [(f["year"], (_inr_cr(f) if unit == "money" else f["value"])) for f in w.get(k, []) if f["year"]]
        if k == "revenue" and c.get("years"):
            continue                     # the Financials section charts revenue from results headlines
        pts = [(y, v) for y, v in dict(pts).items() if v is not None]
        if len(pts) >= 2:
            fmt = (lambda x, short=False: f"₹{x:,.0f} cr") if unit == "money" else (lambda x, short=False: f"{x:,.0f}")
            charts.append(b.bar_chart(sorted(pts), fmt, title, "Wikidata" + ("; US$ figures converted at ₹85/$" if unit == "money" else "")))
    peers = Counter()
    if c["primary"]:
        for o in R.by_segment.get(c["primary"], []):
            n = n12(o, year_ago)
            if n:
                peers[o["name"]] = n
    if len(peers) >= 2:
        charts.append(b.hbar_chart([(n, v, "") for n, v in peers.most_common(10)], lambda x, short=False: f"{x:,.0f}",
                                   f"Attention in {T[c['primary']]['name']}", "Indian business stories naming each company, 12 months"))
    if charts:
        parts.append(section("data", "In numbers", f'<div class="charts">{"".join(charts)}</div>'))
    if c["sharktank"] or c["st_updates"]:
        parts.append(section("sharktank", "On Shark Tank India", sharktank_html(c),
                             "From the Wikipedia season pages. Implied valuation = amount asked or agreed ÷ equity offered; "
                             "deals agreed on air are not always completed afterwards."))
    if c["shelf"]:
        parts.append(section("shelf", f"On the shelf ({s['packs']:,} packs)", shelf_html(c, T),
                             "Packs sold in India as listed in Open Food Facts, Open Beauty Facts, Open Products Facts and "
                             "Open Pet Food Facts (open, crowd-sourced barcode databases). A count of products listed, not of sales."))
    if c["deals"]:
        parts.append(section("deals", f"Deals ({len(c['deals'])})", deals_rows(c["deals"], "../", T),
                             "Read from the headlines by fixed rules: only what the headline states. Investors are those the "
                             "headline names."))
    if c["invested"]:
        inv = "".join(f'<li>{E(", ".join(x["in"]))} · <a href="{E(x["a"]["link"])}" target="_blank" rel="noopener">'
                      f'{E(x["a"]["title"])}</a><div class="pm">{E(x["a"]["published"][:10])} · {E(x["a"]["source"])}</div></li>'
                      for x in c["invested"][:30])
        parts.append(section("investments", f"Backed or bought ({len(c['invested'])})", f'<ul class="news">{inv}</ul>',
                             "Funding headlines that name this company alongside the company raising."))
    if c["primary"]:
        comp = [o for o in R.by_segment.get(c["primary"], []) if o is not c]
        peers_rev = [(o["name"], v, "") for o, v in R.cached(("rev", c["primary"]), lambda: sorted(
            [(o, v) for o, v in ((o, R.latest(o)["fin_rev"]) for o in R.by_segment.get(c["primary"], [])) if v is not None],
            key=lambda x: -x[1]))[:12]]
        if len(peers_rev) >= 2:
            parts.append(section("data_peers", f"Revenue among {T[c['primary']]['name']} companies",
                                 b.hbar_chart(peers_rev, lambda x, short=False: cr(x), "Latest reported revenue",
                                              "₹ crore, latest fiscal year in results headlines"), ""))
        if comp:
            parts.append(section("competitors", f"Others in {T[c['primary']]['name']}",
                                 table(b, R, comp, "../", year_ago, limit=25, tid="cp")))
    parts.append(section("now", f"In the news ({len(c['articles'])})", news_list(c["articles"][:40], data)
                         if c["articles"] else '<p class="muted">No Indian business story names it yet.</p>'))
    if c["papers"]:
        parts.append(section("research", f"Research that names it ({len(c['papers'])})",
                             f'<ul class="papers">{"".join(paper_item(p, data.theories) for p in c["papers"][:25])}</ul>'))
    return b.page(c["name"], head + figs + tabbed(parts), "../", "companies.html", updated)


def screen_form(opts: str, tid: str = "ct") -> str:
    num = lambda label, f, ph=("min", "max"): (f'<label>{label}<span class="pair"><input type="number" data-f="{f}" data-op="min" placeholder="{ph[0]}">'
                                               f'<input type="number" data-f="{f}" data-op="max" placeholder="{ph[1]}"></span></label>')
    chk = lambda label, f: f'<label class="chk"><input type="checkbox" data-f="{f}" data-op="flag"> {label}</label>'
    return (f'<form class="screen" data-for="{tid}" autocomplete="off">'
            f'<label>Search<input type="search" data-f="q" data-op="text" placeholder="name, segment, city, idea"></label>'
            f'<label>Industry<select data-f="ind"><option value="">All industries</option>{opts}</select></label>'
            '<label>Status<select data-f="st"><option value="">Any</option><option value="listed">Listed</option>'
            '<option value="private">Private</option><option value="sub">Part of a group</option></select></label>'
            '<label>Profit or loss<select data-f="pl" data-op="sign"><option value="">Any</option><option value="pos">Profitable</option>'
            '<option value="neg">Loss-making</option></select></label>'
            + num("Founded (year)", "fy", ("from", "to")) + num("Revenue, ₹ cr", "rev") + num("Valuation, ₹ cr", "val")
            + num("Raised 12m, US$ M", "raised") + num("Employees", "emp") + num("News stories, 12m", "news")
            + chk("Has reported financials", "fin") + chk("Raised in last 12 months", "raised") + chk("On Shark Tank India", "shark")
            + chk("Packs on Indian shelves", "packs") + chk("Listed on NSE", "nse") + chk("Has a Wikidata record", "wd")
            + chk("In the brand directory", "dir")
            + '<label class="chk"><button type="reset">Clear filters</button></label></form>'
            f'<div class="screen-bar"><span class="count" data-count-for="{tid}"></span>'
            f'<details><summary>Columns</summary><div class="cols" data-cols-for="{tid}"></div></details>'
            f'<button type="button" data-csv-for="{tid}">Download CSV</button>'
            '<span class="muted small">Click a column header to sort.</span></div>')


def screener_page(b, R: Registry, updated, year_ago) -> str:
    data = R.data
    cos = [c for c in R.cos.values() if c["industry"]]
    inds = Counter(c["industry"] for c in cos)
    opts = "".join(f'<option value="{E(i)}">{E(data.industries.get(i, {"name": i})["name"])} ({n})</option>'
                   for i, n in sorted(inds.items(), key=lambda x: data.industries.get(x[0], {"name": x[0]})["name"]))
    n_wd = sum(1 for c in cos if c["wd"])
    n_listed = sum(1 for c in cos if R.stats(c, year_ago)["status"] == "Listed")
    deals = [dict(d, company=c["name"]) for c in cos for d in c["deals"] if d["a"]["published"] >= year_ago]
    deals.sort(key=lambda d: d["a"]["published"], reverse=True)
    raised = sum(d["usd_m"] or 0 for d in deals if d["a"]["event"] == "funding")
    figs = b.tiles([(f"{len(cos):,}", "companies and brands", ""), (f"{n_wd:,}", "with a Wikidata record", ""),
                    (f"{n_listed:,}", "listed", ""), (f"{len(deals):,}", "deals in the news, 12m", ""),
                    (money(raised) or "–", "funding stated in headlines, 12m", "")])
    charts = [b.hbar_chart([(data.industries.get(i, {"name": i})["name"], n, "") for i, n in inds.most_common(12)],
                           lambda x, short=False: f"{x:,.0f}", "Companies by industry", "companies placed in each industry")]
    by_ind_raise = Counter()
    for c in cos:
        for d in c["deals"]:
            if d["a"]["published"] >= year_ago and d["a"]["event"] == "funding" and d["usd_m"]:
                by_ind_raise[c["industry"]] += d["usd_m"]
    if by_ind_raise:
        charts.append(b.hbar_chart([(data.industries.get(i, {"name": i})["name"], v, "") for i, v in by_ind_raise.most_common(12)],
                                   lambda x, short=False: money(x), "Funding stated in headlines, by industry",
                                   f"last 12 months, approximate at ₹{INR_PER_USD:.0f}/$"))
    found = Counter(c["wd"]["founded"][:3] + "0s" for c in cos if c["wd"] and c["wd"].get("founded"))
    if found:
        charts.append(b.bar_chart(sorted((k, v) for k, v in found.items() if k >= "1900s"), lambda x, short=False: f"{x:,.0f}",
                                  "Companies by decade founded", "companies with a founding date in Wikidata"))
    body = (f'<div class="page-head">{icon("building", "blue", "xl")}<div><p class="eyebrow">Company screener</p>'
            f'<h1>Every company, every segment</h1></div></div>'
            '<p class="lede">Indian consumer and fintech companies and the brands in each segment, with facts, deals, news and '
            'research. Sort any column, filter by industry or name, open a company for its full profile.</p>' + figs
            + (f'<section id="overview"><h2>{icon("chart", "blue")}At a glance</h2><div class="charts">{"".join(charts)}</div></section>')
            + f'<section id="all"><h2>{icon("grid", "gray")}Screener</h2>' + screen_form(opts)
            + table(b, R, cos, "", year_ago, industry_col=True) + '</section>'
            + (f'<section id="deals"><h2>{icon("coins", "green")}Latest deals</h2>{deals_rows(deals[:60], "", data.products, True)}</section>' if deals else ""))
    if data.extracted:
        body += (f'<section><h2>{icon("doc", "purple")}Analysed from IPO filings</h2><div class="cards">'
                 + "".join(b.company_card(data, d) for d in data.extracted) + '</div></section>')
    return b.page("Companies", body, "", "companies.html", updated)


def write_all(b, data, L, out, updated, year_ago) -> Registry:
    R = Registry(data, L)
    (out / "co").mkdir(exist_ok=True)
    for c in R.cos.values():
        (out / f"co/{c['slug']}.html").write_text(company_page(b, R, c, updated, year_ago), encoding="utf-8")
    (out / "companies.html").write_text(screener_page(b, R, updated, year_ago), encoding="utf-8")
    return R
