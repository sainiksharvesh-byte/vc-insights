"""The research database part of the website: Explore (industry → product picker), one page
per product, and the theory library.

Everything shown for a product is linked to it by the product's terms (config/products.toml):
- research papers: found for the product by the OpenAlex collector;
- consumer insights and market numbers: statements and figures from IPO filings in the
  product's industry that name the product ("industry-wide" when they name no product);
- companies: filings in the industry (named first when their business overview names the product).
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter, defaultdict

from ..products import products_in

E = html.escape
# Explore groups industries by these sector groups; an industry in any other sector goes under "Other".
SECTOR_GROUPS = [("Fintech", {"fintech"}), ("D2C and consumer brands", {"d2c", "consumer_brand"}),
                 ("Consumer services", {"consumer_services"})]


def grouped_industries(data, L) -> list[tuple[str, list[str]]]:
    """[(group name, [industry ids in config order])], only industries that have products."""
    out, placed = [], set()
    for name, sectors in SECTOR_GROUPS:
        ids = [i for i, ind in data.industries.items() if ind["sector"] in sectors and L.by_industry.get(i)]
        placed.update(ids)
        if ids:
            out.append((name, ids))
    rest = [i for i in data.industries if i not in placed and L.by_industry.get(i)]
    if rest:
        out.append(("Other", rest))
    return out


# ----------------------------------------------------------------- linking

class Links:
    """Which papers, statements, numbers and companies belong to each product."""

    def __init__(self, data):
        self.data = data
        P = data.products
        self.by_industry = defaultdict(list)            # industry -> [product ids], config order
        for pid, p in P.items():
            self.by_industry[p["industry"]].append(pid)

        self.papers = {pid: [data.papers[i] for i in data.paper_links.get(pid, []) if i in data.papers] for pid in P}

        self.claims, self.claims_wide = defaultdict(list), defaultdict(list)
        for c in data.claims:
            ind = c["industry"]
            hits = products_in(" ".join([c["subject"], c["statement"], c["quote"]]), ind)
            for pid in hits:
                self.claims[pid].append(c)
            if not hits and ind:
                self.claims_wide[ind].append(c)

        self.market, self.market_wide = defaultdict(list), defaultdict(list)
        for f in data.facts:
            if f["subject_type"] != "market" or not f["trusted"] or not f["method"].startswith("llm:"):
                continue
            d = data.by_id.get(f["document_id"])
            ind = d["industry"] if d else None
            hits = products_in(f"{f['entity']} {f['label'] or ''}", ind)
            for pid in hits:
                self.market[pid].append(f)
            if not hits and ind:
                self.market_wide[ind].append(f)
        for f in data.upi:                               # government UPI statistics
            self.market["upi"].append(f)

        self.companies = defaultdict(list)               # pid -> [(doc, names_product)]
        for d in data.extracted:
            prof = d["profile"] or {}
            text = " ".join([d.get("summary") or "", prof.get("sub_segment") or "", prof.get("how_it_makes_money") or "",
                             " ".join(prof.get("revenue_streams", []))])
            named = set(products_in(text, d["industry"]))
            for pid in self.by_industry.get(d["industry"], []):
                self.companies[pid].append((d, pid in named))
        for pid in self.companies:
            self.companies[pid].sort(key=lambda t: not t[1])

        self.theory_papers = defaultdict(list)           # theory -> [(paper, [pids])]
        self.paper_products = defaultdict(list)
        for pid, ps in self.papers.items():
            for p in ps:
                self.paper_products[p["id"]].append(pid)
        for p in data.papers.values():
            for t in p["theories"]:
                self.theory_papers[t].append(p)

    def theories_for(self, pids) -> Counter:
        c = Counter()
        seen = set()
        for pid in pids:
            for p in self.papers[pid]:
                if p["id"] not in seen:
                    seen.add(p["id"])
                    c.update(p["theories"])
        return c


# ----------------------------------------------------------------- pieces

def paper_url(p) -> str:
    return p["doi"] or f"https://openalex.org/{p['id']}"


def authors_short(p) -> str:
    a = p["authors"]
    if not a:
        return ""
    return a[0] + (" et al." if len(a) > 2 else f" and {a[1]}" if len(a) == 2 else "")


def paper_item(p, theories, root="../") -> str:
    tags = "".join(f'<a class="tag" href="{root}theories.html#{t}">{E(theories[t]["name"])}</a>'
                   for t in p["theories"] if t in theories)
    meta = " · ".join(x for x in [authors_short(p), str(p["year"] or ""), p["venue"] or "",
                                  f'cited {p["cited_by"]:,}×' if p["cited_by"] else ""] if x)
    finds = "".join(f"<blockquote>“{E(s)}”</blockquote>" for s in p["findings"])
    free = (f' · <a href="{E(p["oa_url"])}" target="_blank" rel="noopener">free full text</a>' if p["oa_url"] else "")
    return (f'<li class="paper"><a class="pt" href="{E(paper_url(p))}" target="_blank" rel="noopener">{E(p["title"])}</a>'
            f'<div class="pm">{E(meta)}</div>'
            + (f'<div class="pf"><span class="muted">Key findings, in the paper\'s words:</span>{finds}</div>' if finds else "")
            + (f'<div class="ptags">{tags}</div>' if tags else "")
            + f'<details><summary>Abstract{free}</summary><p>{E(p["abstract"])}</p></details></li>')


def cited(p) -> str:
    return f" · cited {p['cited_by']:,}×" if p["cited_by"] else ""


def theory_chips(counter: Counter, theories, root="../", limit=12) -> str:
    if not counter:
        return ""
    items = "".join(
        f'<li><a href="{root}theories.html#{t}"><b>{E(theories[t]["name"])}</b></a> '
        f'<span class="muted">· {n} paper{"s" if n != 1 else ""}</span><br>{E(theories[t]["idea"])}</li>'
        for t, n in counter.most_common(limit) if t in theories)
    return f'<ul class="theories">{items}</ul>'


# ----------------------------------------------------------------- product page

def product_page(b, data, L: Links, pid, updated) -> str:
    p = data.products[pid]
    ind_id = p["industry"]
    ind = data.industries.get(ind_id, {"name": ind_id})
    papers = L.papers[pid]
    claims, wide = L.claims[pid], L.claims_wide[ind_id]
    market, mwide = L.market[pid], L.market_wide[ind_id]
    comps = L.companies[pid]
    siblings = " · ".join(f'<a href="{s}.html">{E(data.products[s]["name"])}</a>' if s != pid else f"<b>{E(data.products[s]['name'])}</b>"
                          for s in L.by_industry[ind_id])
    parts = [f'<p class="crumb"><a href="../explore.html">Explore</a> / '
             f'<a href="../industry/{E(ind_id)}.html">{E(ind["name"])}</a></p>',
             f'<h1>{E(p["name"])}</h1>',
             f'<p class="lede">Everything the database holds on {E(p["name"].lower())} in India: research on how '
             f'consumers choose, the theories behind it, and numbers from IPO filings.</p>',
             b.tiles([(str(len(papers)), "research papers", ""),
                      (str(len(L.theories_for([pid]))), "theories used", ""),
                      (str(len(claims) + len(wide)), "insights from filings", ""),
                      (str(len(market) + len(mwide)), "market figures", ""),
                      (str(len(comps)), "companies with filings", "")]),
             f'<p class="muted">Other products in {E(ind["name"])}: {siblings}</p>']

    th = L.theories_for([pid])
    if th:
        parts.append('<section><h2>Theories that explain this consumer</h2>'
                     '<p class="muted">Consumer-behaviour and adoption theories used by the papers below, most used first.</p>'
                     + theory_chips(th, data.theories) + '</section>')

    if papers:
        s = data.searches.get(pid) or {}
        parts.append(f'<section><h2>Research papers</h2><p class="muted">{len(papers)} most relevant of '
                     f'{s.get("found", 0):,} papers on {E(p["name"].lower())} and Indian consumers (OpenAlex). '
                     f'Findings are copied word for word from each abstract, never rewritten.</p>'
                     f'<ul class="papers">{"".join(paper_item(x, data.theories) for x in papers)}</ul></section>')
    else:
        parts.append('<section><h2>Research papers</h2><p class="muted">Not collected yet; the daily run adds them.</p></section>')

    if claims or wide:
        parts.append('<section><h2>Consumer behaviour and trends from IPO filings</h2>'
                     '<p class="muted">From the research reports inside IPO filings. Each point keeps the sentence it came from.</p>'
                     + (f'<h3>About {E(p["name"].lower())}</h3>{b.claims_html(claims, data, "../", show_company=True)}' if claims else "")
                     + (f'<details class="more"><summary>Industry-wide: {len(wide)} points about {E(ind["name"].lower())}</summary>'
                        f'{b.claims_html(wide, data, "../", show_company=True)}</details>' if wide else "")
                     + '</section>')

    if market or mwide:
        parts.append('<section><h2>Market size and growth</h2>'
                     + (b.facts_table(market, data, "../", rows_by="entity", who="Market or segment") if market else
                        f'<p class="muted">No figure names {E(p["name"].lower())} yet.</p>')
                     + (f'<details class="more"><summary>Industry-wide figures ({len(mwide)})</summary>'
                        f'{b.facts_table(mwide, data, "../", rows_by="entity", who="Market or segment")}</details>' if mwide else "")
                     + '</section>')

    if comps:
        cards = "".join(b.company_card(data, d, "../") for d, _ in comps)
        parts.append(f'<section><h2>Companies and competitors</h2><p class="muted">Companies in {E(ind["name"])} whose '
                     f'IPO filings have been read. Open one for its business model, unit economics and peers.</p>'
                     f'<div class="cards">{cards}</div></section>')
    elif not (claims or wide or market or mwide):
        parts.append(f'<section><h2>From IPO filings</h2><p class="muted">No company in {E(ind["name"])} has filed for '
                     f'an IPO since tracking began. Market size, unit economics and competitors appear here as soon as one does.</p></section>')
    return b.page(p["name"], "".join(parts), "../", "explore.html", updated)


# ----------------------------------------------------------------- explore

def explore_json(b, data, L: Links) -> dict:
    """Compact data for the Explore page (abstracts stay on the product pages)."""
    T = data.theories
    inds = []
    for sname, ids in grouped_industries(data, L):
        for iid in ids:
            inds.append({"id": iid, "name": data.industries[iid]["name"], "sector": sname,
                         "products": [{"id": pid, "name": data.products[pid]["name"]} for pid in L.by_industry[iid]]})
    prods = {}
    for pid, p in data.products.items():
        ind = p["industry"]

        def claim(c, wide):
            d = data.by_id.get(c["document_id"])
            return {"s": c["subject"], "t": c["statement"], "q": c["quote"], "k": c["kind"], "w": wide,
                    "co": d["company"] if d else "", "cu": f"company/{d['slug']}.html" if d else "",
                    "u": f'{d["file_url"]}#page={c["page"]}' if d and d.get("file_url") else ""}

        def fact(f, wide):
            d = data.by_id.get(f["document_id"])
            return {"e": f["entity"], "m": b.metric_name(f["metric"], f["label"]),
                    "v": b.fmt_value(f["value"], f["unit"]), "p": b.period_label(f["period"]), "w": wide,
                    "co": (d["company"] if d and d["source_id"] == "sebi_drhp" else "MeitY via data.gov.in"),
                    "u": f'{d["file_url"]}#page={f["page"]}' if d and d.get("file_url") and f["page"] else ""}

        prods[pid] = {
            "name": p["name"], "industry": ind,
            "papers": [{"id": x["id"], "t": x["title"], "y": x["year"], "v": x["venue"] or "", "a": authors_short(x),
                        "c": x["cited_by"], "f": x["findings"], "th": x["theories"], "u": paper_url(x),
                        "oa": x["oa_url"] or ""} for x in L.papers[pid]],
            "insights": [claim(c, False) for c in L.claims[pid]] + [claim(c, True) for c in L.claims_wide[ind]],
            "market": [fact(f, False) for f in L.market[pid]] + [fact(f, True) for f in L.market_wide[ind]],
            "companies": [{"n": d["company"], "u": f"company/{d['slug']}.html", "named": named,
                           "d": (d["profile"] or {}).get("sub_segment") or (d.get("summary") or "")[:160]}
                          for d, named in L.companies[pid]],
        }
    theories = {t: {"n": v["name"], "i": v["idea"]} for t, v in T.items()}
    kinds = dict(b.KIND_NAMES)
    return {"industries": inds, "products": prods, "theories": theories, "kinds": kinds}


def explore_page(b, data, L: Links, updated) -> str:
    n_p = len(data.papers)
    return b.page("Explore", f"""<h1>Explore the research database</h1>
<p class="lede">Choose an industry, then a product. You get every research paper on how Indian consumers buy it,
the theories behind their behaviour, and the market numbers, consumer insights and companies from IPO filings.</p>
<div class="picker">
  <label>Industry<select id="ind"><option value="">Choose an industry…</option></select></label>
  <label>Product<select id="prod" disabled><option value="">Choose a product…</option></select></label>
  <label class="grow">Search within results<input id="eq" type="search" placeholder="e.g. trust, Gen Z, price, Tier 2"></label>
</div>
<div class="chips" id="types"></div>
<div id="out"><p class="muted">{n_p:,} research papers across {len(data.products)} products in
{len(L.by_industry)} industries. Pick an industry to start, or browse below.</p>
{browse_html(data, L, "")}</div>
<script>window.EXPLORE_URL = "assets/explore.json";</script>
<script src="assets/explore.js"></script>""", "", "explore.html", updated)


def browse_html(data, L: Links, root="") -> str:
    out = []
    for sname, ids in grouped_industries(data, L):
        cards = []
        for iid in ids:
            ind = data.industries[iid]
            prods = L.by_industry[iid]
            n = len({x["id"] for pid in prods for x in L.papers[pid]})
            links = " · ".join(f'<a href="{root}product/{pid}.html">{E(data.products[pid]["name"])}</a>' for pid in prods)
            cards.append(f'<div class="card"><a class="ct" href="{root}industry/{iid}.html">{E(ind["name"])}</a>'
                         f'<div class="cs">{len(prods)} products · {n} papers</div><p>{links}</p></div>')
        if cards:
            out.append(f'<h2 class="group">{E(sname)}</h2><div class="cards">{"".join(cards)}</div>')
    return "".join(out)


# ----------------------------------------------------------------- theories

def theories_page(b, data, L: Links, updated) -> str:
    T = data.theories
    groups = defaultdict(list)
    for tid, t in T.items():
        groups[t["group"]].append(tid)
    toc, body = [], []
    for g, tids in groups.items():
        tids.sort(key=lambda t: -len(L.theory_papers[t]))
        toc.append(f'<li><b>{E(g)}</b>: ' + ", ".join(f'<a href="#{t}">{E(T[t]["name"])}</a>' for t in tids) + '</li>')
        for tid in tids:
            t = T[tid]
            ps = sorted(L.theory_papers[tid], key=lambda p: -p["cited_by"])
            used = Counter(pid for p in ps for pid in L.paper_products[p["id"]])
            prods = ", ".join(f'<a href="product/{pid}.html">{E(data.products[pid]["name"])}</a> ({n})'
                              for pid, n in used.most_common(12))
            top = "".join(f'<li><a href="{E(paper_url(p))}" target="_blank" rel="noopener">{E(p["title"])}</a> '
                          f'<span class="muted">{E(authors_short(p))}, {p["year"] or ""}{cited(p)}</span></li>'
                          for p in ps[:6])
            body.append(f'<section id="{tid}"><p class="crumb">{E(t["group"])}</p><h2>{E(t["name"])}</h2>'
                        f'<p><b>The idea.</b> {E(t["idea"])}</p><p><b>Why it matters to an investor.</b> {E(t["so_what"])}</p>'
                        + (f'<p class="muted">Used in {len(ps)} papers in the database. Products: {prods}</p>' if ps else
                           '<p class="muted">No paper in the database names it yet.</p>')
                        + (f'<h3>Most-cited papers using it</h3><ul class="plain">{top}</ul>' if top else "")
                        + '</section>')
    return b.page("Theories", '<h1>Theory library</h1><p class="lede">The consumer-behaviour and adoption theories '
                  'that research on Indian consumers uses, in plain words, with the papers and products where each '
                  f'appears.</p><section><ul class="plain">{"".join(toc)}</ul></section>{"".join(body)}',
                  "", "theories.html", updated)


def write_all(b, data, out, updated) -> dict:
    L = Links(data)
    (out / "product").mkdir(exist_ok=True)
    for pid in data.products:
        (out / f"product/{pid}.html").write_text(product_page(b, data, L, pid, updated), encoding="utf-8")
    (out / "explore.html").write_text(explore_page(b, data, L, updated), encoding="utf-8")
    (out / "theories.html").write_text(theories_page(b, data, L, updated), encoding="utf-8")
    (out / "assets" / "explore.json").write_text(json.dumps(explore_json(b, data, L), ensure_ascii=False,
                                                            separators=(",", ":")), encoding="utf-8")
    return {"products": len(data.products), "papers": len(data.papers), "links": L}
