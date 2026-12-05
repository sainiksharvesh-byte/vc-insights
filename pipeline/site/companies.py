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

from ..collectors.companies_wd import load_all as load_wd, norm
from ..collectors.news import EVENT_NAMES
from ..deals import INR_PER_USD, money, parse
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


def not_company(r: dict) -> bool:
    """Wikidata items that came in through a business-like statement but are not companies:
    branches, non-profits, universities, government departments."""
    return bool(set(r.get("type", [])) & NOT_COMPANY_TYPES) or bool(NOT_COMPANY_DESC.search(r.get("description", "")))


class Registry:
    def __init__(self, data, L):
        from ..config import DATA_DIR
        T = data.products
        self.data, self.L = data, L
        wd = {q: r for q, r in load_wd().items() if not not_company(r)}
        lookup = {k: v["id"] for k, v in (read_json(DATA_DIR / "companies" / "lookup.json", {}) or {}).items() if v.get("id")}
        by_norm = {}
        for q, r in wd.items():
            for n in [r["name"], *r.get("aliases", [])]:
                if norm(n):
                    by_norm.setdefault(norm(n), q)
        self.cos: dict[str, dict] = {}

        def get(key, name):
            c = self.cos.get(key)
            if c is None:
                c = self.cos[key] = {"key": key, "names": Counter(), "wd": wd.get(key), "segments": Counter(), "articles": [],
                                     "deals": [], "invested": [], "papers": [], "filing": None}
            c["names"][name] += 1
            return c

        # 1. Wikidata companies in scope
        for q, r in wd.items():
            lab = r.get("labels", {})
            text = " ".join([r["description"]] + [lab.get(x, "") for k in ("type", "industry", "products") for x in r.get(k, [])])
            segs = [t for t in products_in(text) if not wrong_topic(text, T[t])]
            if segs:
                c = get(q, r["name"])
                c["segments"].update({t: 1 for t in segs})
                c["wd_segments"] = segs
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
                key = lookup.get(k) or by_norm.get(k) or "n:" + k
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
        # names, slugs, primary segment
        used = set()
        for key, c in self.cos.items():
            c["name"] = c["wd"]["name"] if c["wd"] and c["wd"].get("name") else c["names"].most_common(1)[0][0]
            base = re.sub(r"[^a-z0-9]+", "-", c["name"].lower()).strip("-")[:50] or "company"
            slug = base if base not in used else f"{base}-{key.replace('n:', '').replace(' ', '-')}"[:70]
            used.add(slug)
            c["slug"] = slug
            c["articles"].sort(key=lambda a: a["published"], reverse=True)
            c["deals"].sort(key=lambda d: d["a"]["published"], reverse=True)
            prods = [t for t, _ in c["segments"].most_common() if T[t]["kind"] == "product"]
            cats = [t for t, _ in c["segments"].most_common() if T[t]["kind"] == "category"]
            c["primary"] = (prods or cats or [None])[0]
            c["industry"] = T[c["primary"]]["industry"] if c["primary"] else c.get("filing_industry")
        self.by_segment = defaultdict(list)
        for c in self.cos.values():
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
    def stats(self, c, year_ago):
        arts12 = [a for a in c["articles"] if a["published"] >= year_ago]
        deals12 = [d for d in c["deals"] if d["a"]["published"] >= year_ago]
        w = c["wd"] or {}
        listed = bool(w.get("exchange")) or bool(w.get("tickers"))
        parent = [w["labels"].get(q, "") for q in w.get("parent", []) + w.get("owners", [])] if w else []
        return {"stories": len(arts12), "deals": len(deals12),
                "raised": sum(d["usd_m"] or 0 for d in deals12 if d["a"]["event"] == "funding"),
                "last_deal": c["deals"][0]["a"]["published"][:10] if c["deals"] else "",
                "founded": w.get("founded", ""), "hq": ", ".join(w["labels"].get(q, "") for q in w.get("hq", [])[:1]) if w else "",
                "status": "Listed" if listed else ("Part of " + parent[0] if parent and parent[0] else ("Private" if w else "")),
                "employees": (w.get("employees") or [{}])[-1].get("value") if w.get("employees") else None,
                "revenue_cr": _inr_cr(w["revenue"][-1]) if w.get("revenue") and _inr_cr(w["revenue"][-1]) else None}


# -------------------------------------------------------------------- rendering

def _seg_links(c, T, root, n=3):
    return ", ".join(f'<a href="{root}product/{t}.html">{E(T[t]["name"])}</a>' for t, _ in c["segments"].most_common(n))


def table(b, R: Registry, cos, root="../", year_ago="", limit=None, tid="ct", industry_col=False) -> str:
    T = R.data.products
    rows = []
    cos = sorted(cos, key=lambda c: (-len([a for a in c["articles"] if a["published"] >= year_ago]), -bool(c["wd"]), c["name"]))
    for c in cos[:limit] if limit else cos:
        s = R.stats(c, year_ago)
        desc = (c["wd"] or {}).get("description", "")
        ind = R.data.industries.get(c["industry"] or "", {}).get("name", "")
        rows.append(
            f'<tr data-ind="{E(c["industry"] or "")}"><td><a href="{root}co/{c["slug"]}.html"><b>{E(c["name"])}</b></a>'
            f'<div class="pm">{E(desc[:90])}</div></td>'
            + (f'<td class="left">{E(ind)}</td>' if industry_col else "")
            + f'<td class="left">{_seg_links(c, T, root, 2)}</td>'
            f'<td class="num" data-v="{E(s["founded"] or "0")}">{E(s["founded"])}</td>'
            f'<td class="left">{E(s["hq"])}</td><td class="left">{E(s["status"])}</td>'
            f'<td class="num" data-v="{s["revenue_cr"] or 0:.0f}">{f"₹{s["revenue_cr"]:,.0f} cr" if s["revenue_cr"] else ""}</td>'
            f'<td class="num" data-v="{s["employees"] or 0:.0f}">{f"{s["employees"]:,.0f}" if s["employees"] else ""}</td>'
            f'<td class="num" data-v="{s["stories"]}">{s["stories"] or ""}</td>'
            f'<td class="num" data-v="{s["raised"]:.3f}">{money(s["raised"]) if s["raised"] else ""}</td>'
            f'<td class="num" data-v="{E(s["last_deal"])}">{E(s["last_deal"])}</td></tr>')
    head = ('<thead><tr><th data-sort="t">Company</th>' + ('<th data-sort="t">Industry</th>' if industry_col else "")
            + '<th data-sort="t">Segments</th><th class="num" data-sort="n">Founded</th><th data-sort="t">HQ</th>'
            '<th data-sort="t">Status</th><th class="num" data-sort="n">Revenue</th><th class="num" data-sort="n">Employees</th>'
            '<th class="num" data-sort="n">News, 12m</th><th class="num" data-sort="n">Raised, 12m</th>'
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
                   "in Indian business news. Revenue and employees are Wikidata's latest figure; raised is the sum of amounts "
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
            f'{"".join(f"<span class=tag>{E(t)}</span>" for t in w.get("tickers", [])[:2])}</div></div></div>'
            + (f'<p class="lede">{E(w["description"][:1].upper() + w["description"][1:])}.</p>' if w.get("description") else ""))
    figs = b.tiles([(x, l, "") for x, l in [
        (s["founded"] or "–", "founded"), (s["hq"] or "–", "headquarters"),
        (fig_text(w.get("revenue")) or "–", "revenue (Wikidata)"), (fig_text(w.get("employees"), "count") or "–", "employees"),
        (str(len(c["articles"])), "Indian news stories"), (str(len(c["deals"])), "deals in the news")]])
    facts = [("What it is", L("type", 4)), ("Industry", L("industry")), ("Products", L("products", 10)),
             ("Founders", L("founders")), ("Chief executive", L("ceo", 2)), ("Parent / owners", ", ".join(x for x in [L("parent"), L("owners")] if x)),
             ("Subsidiaries", L("subsidiaries", 12)), ("Listed on", L("exchange")), ("Ticker", ", ".join(w.get("tickers", []))),
             ("ISIN", w.get("isin", "")), ("LEI", w.get("lei", "")),
             ("Net profit", fig_text(w.get("net_profit"))), ("Total assets", fig_text(w.get("assets"))),
             ("Market value", fig_text(w.get("market_cap")))]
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
    parts = [section("profile", "Profile",
                     (f'<div class="scroll"><table class="data facts">{rows}</table></div>' if rows else
                      '<p class="muted">No structured record in Wikidata yet; this company is known from the news.</p>')
                     + (f'<h3>Segments</h3><p>{segs}</p>' if segs else "")
                     + (f'<p class="small">{" · ".join(links)}</p>' if links else ""),
                     "From Wikidata (open data, figures with the year they refer to) and the database's own news and filings.")]
    # charts
    charts = []
    months = Counter(a["published"][:7] for a in c["articles"])
    if len(months) >= 2:
        ms = sorted(months)[-24:]
        charts.append(b.bar_chart([(m[2:4] + "/" + m[5:], months[m]) for m in ms], lambda x, short=False: f"{x:,.0f}",
                                  "Indian news stories per month", "one per story; coverage grows daily"))
    for k, title, unit in (("revenue", "Revenue by year", "money"), ("employees", "Employees by year", "count")):
        pts = [(f["year"], (_inr_cr(f) if unit == "money" else f["value"])) for f in w.get(k, []) if f["year"]]
        pts = [(y, v) for y, v in dict(pts).items() if v is not None]
        if len(pts) >= 2:
            fmt = (lambda x, short=False: f"₹{x:,.0f} cr") if unit == "money" else (lambda x, short=False: f"{x:,.0f}")
            charts.append(b.bar_chart(sorted(pts), fmt, title, "Wikidata" + ("; US$ figures converted at ₹85/$" if unit == "money" else "")))
    peers = Counter()
    if c["primary"]:
        for o in R.by_segment.get(c["primary"], []):
            n = sum(1 for a in o["articles"] if a["published"] >= year_ago)
            if n:
                peers[o["name"]] = n
    if len(peers) >= 2:
        charts.append(b.hbar_chart([(n, v, "") for n, v in peers.most_common(10)], lambda x, short=False: f"{x:,.0f}",
                                   f"Attention in {T[c['primary']]['name']}", "Indian business stories naming each company, 12 months"))
    if charts:
        parts.append(section("data", "In numbers", f'<div class="charts">{"".join(charts)}</div>'))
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
        if comp:
            parts.append(section("competitors", f"Others in {T[c['primary']]['name']}",
                                 table(b, R, comp, "../", year_ago, limit=25, tid="cp")))
    parts.append(section("now", f"In the news ({len(c['articles'])})", news_list(c["articles"][:40], data)
                         if c["articles"] else '<p class="muted">No Indian business story names it yet.</p>'))
    if c["papers"]:
        parts.append(section("research", f"Research that names it ({len(c['papers'])})",
                             f'<ul class="papers">{"".join(paper_item(p, data.theories) for p in c["papers"][:25])}</ul>'))
    toc = [("profile", "Profile"), ("data", "In numbers"), ("deals", "Deals"), ("investments", "Investments"),
           ("competitors", "Competitors"), ("now", "News"), ("research", "Research")]
    have = {p[len('<section id="'):].split('"')[0] for p in parts}
    nav = ('<aside><p class="eyebrow">On this page</p><nav class="toc">'
           + "".join(f'<a href="#{k}">{E(n)}</a>' for k, n in toc if k in have) + '</nav></aside>')
    return b.page(c["name"], head + figs + f'<div class="report">{nav}<div>{"".join(parts)}</div></div>', "../", "companies.html", updated)


def screener_page(b, R: Registry, updated, year_ago) -> str:
    data = R.data
    cos = [c for c in R.cos.values() if c["industry"]]
    inds = Counter(c["industry"] for c in cos)
    opts = "".join(f'<option value="{E(i)}">{E(data.industries.get(i, {"name": i})["name"])} ({n})</option>'
                   for i, n in sorted(inds.items(), key=lambda x: data.industries.get(x[0], {"name": x[0]})["name"]))
    n_wd = sum(1 for c in cos if c["wd"])
    n_listed = sum(1 for c in cos if c["wd"] and (c["wd"].get("exchange") or c["wd"].get("tickers")))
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
            + f'<section id="all"><h2>{icon("grid", "gray")}Screener</h2><div class="picker" style="margin-bottom:12px">'
            f'<label>Industry<select class="indf" data-for="ct"><option value="">All industries</option>{opts}</select></label>'
            f'<label class="grow">Name or segment<input class="lf" data-for="ct" type="search" placeholder="e.g. Lenskart, UPI, Bengaluru"></label></div>'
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
