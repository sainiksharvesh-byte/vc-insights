"""Working tools on top of the database, for investors and for students and researchers.

- investors.html      every investor named in funding headlines: deals, companies, industries, rounds,
                      co-investors (who is active in a space, who invests with whom)
- opportunities.html  the opportunity radar: every product placed by fixed, stated rules into white
                      space, emerging, hot and funded, crowded, cooling or steady, with the signals behind it
- gaps.html           research gaps and thesis ideas: products that are commercially active but thinly
                      studied, untested theories, missing methods, places and people
- watchlist.html      products and companies the reader starred (kept in their browser only)
- product/<id>.bib / .ris / -memo.md   references for citation managers and a research memo starter

Everything is counted or assembled from the records the site already shows; nothing is generated.
"""
from __future__ import annotations

import html
import re
from collections import Counter, defaultdict
from statistics import median

from ..collectors.companies_wd import norm
from ..deals import parse as deal_parse
from ..evidence import GROUP_NAMES, METHOD_NAMES, REGION, gaps as ev_gaps, summarise
from .research import YEAR_AGO, section

E = html.escape
FUNDING = {"funding"}


def _ind_name(data, i):
    return data.industries.get(i, {"name": i or "Other"})["name"]


def _ind_opts(data, ids) -> str:
    c = Counter(ids)
    return "".join(f'<option value="{E(i)}">{E(_ind_name(data, i))} ({n})</option>'
                   for i, n in sorted(c.items(), key=lambda x: _ind_name(data, x[0])))


def _bar(noun: str, tid: str) -> str:
    return (f'<div class="screen-bar"><span class="count" data-count-for="{tid}"></span>'
            f'<button type="button" data-csv-for="{tid}">Download CSV</button>'
            '<span class="muted small">Click a column header to sort.</span></div>')


# ------------------------------------------------------------------------------------------- citations

def _bib_key(p) -> str:
    first = (p.get("authors") or ["anon"])[0].split()[-1] if p.get("authors") else "anon"
    word = next((w for w in re.findall(r"[A-Za-z]{4,}", p["title"] or "")), "paper")
    return re.sub(r"[^A-Za-z0-9]", "", f"{first}{p.get('year') or ''}{word}")[:40] or p["id"]


def _bib_esc(s: str) -> str:
    return (s or "").replace("\\", " ").replace("{", "(").replace("}", ")").replace("%", "\\%").replace("&", "\\&")


def bibtex(papers) -> str:
    out, used = [], Counter()
    for p in papers:
        k = _bib_key(p)
        used[k] += 1
        if used[k] > 1:
            k += chr(96 + used[k])
        kind = "phdthesis" if p.get("type") == "dissertation" else "book" if p.get("type") == "book" else "article"
        fields = [("title", p["title"]), ("author", " and ".join(p.get("authors") or [])), ("year", str(p.get("year") or "")),
                  ("journal" if kind == "article" else "publisher", p.get("venue") or ""),
                  ("doi", (p.get("doi") or "").replace("https://doi.org/", "")),
                  ("url", p.get("oa_url") or p.get("doi") or f"https://openalex.org/{p['id']}")]
        body = ",\n".join(f"  {f} = {{{_bib_esc(v)}}}" for f, v in fields if v)
        out.append(f"@{kind}{{{k},\n{body}\n}}")
    return "\n\n".join(out) + "\n"


def ris(papers) -> str:
    out = []
    for p in papers:
        ty = "THES" if p.get("type") == "dissertation" else "BOOK" if p.get("type") == "book" else "JOUR"
        lines = [f"TY  - {ty}", f"TI  - {p['title']}"] + [f"AU  - {a}" for a in (p.get("authors") or [])]
        lines += [f"PY  - {p.get('year') or ''}", f"JO  - {p.get('venue') or ''}"]
        if p.get("doi"):
            lines.append(f"DO  - {p['doi'].replace('https://doi.org/', '')}")
        lines.append(f"UR  - {p.get('oa_url') or p.get('doi') or 'https://openalex.org/' + p['id']}")
        if p.get("abstract"):
            lines.append(f"AB  - {p['abstract'][:3000]}")
        out.append("\n".join(lines) + "\nER  - ")
    return "\n\n".join(out) + "\n"


# ------------------------------------------------------------------------------------------- per-product numbers

def product_rows(data, L, R) -> dict[str, dict]:
    """The signals behind the radar and the gaps page, one row per product."""
    T = data.products
    rows = {}
    for t, v in T.items():
        if v["kind"] != "product":
            continue
        m = L.mom[t]
        raised = 0.0
        for a in L.deals(t):
            if a["event"] in FUNDING:
                d = deal_parse(a["title"])
                raised += (d or {}).get("usd_m") or 0
        cos = [c for c in R.by_segment.get(t, []) if not c.get("investor")]
        ev = summarise(L.papers[t])
        news_up = m["news_ok"] and m["news_90"] >= 4 and m["news_90"] > 1.25 * max(m["news_prev_90"], 1)
        rows[t] = {"id": t, "name": v["name"], "industry": v["industry"], "interest": m["interest_rel"], "news_90": m["news_90"],
                   "news_prev": m["news_prev_90"], "news_up": news_up, "deals": m["deals"], "raised": raised,
                   "entrants": m["entrants"], "companies": len(cos), "papers": len(L.papers[t]), "heat": m.get("heat"),
                   "label": m["label"][0], "news_12m": sum(1 for a in L.articles.get(t, []) if a["published"] >= YEAR_AGO),
                   "ev": ev, "gaps": ev_gaps(ev)}
    return rows


def classify(rows: dict[str, dict]) -> None:
    """Radar zone for every product, by stated rules (shown on the page)."""
    med_cos = median([r["companies"] for r in rows.values()] or [0])
    p75_cos = sorted(r["companies"] for r in rows.values())[int(0.75 * (len(rows) - 1))] if rows else 0
    for r in rows.values():
        demand_up = (r["interest"] is not None and r["interest"] >= 5) or r["news_up"]
        funded = r["deals"] >= 3 or r["raised"] >= 25
        crowded = r["companies"] >= p75_cos
        why = []
        if r["interest"] is not None:
            why.append(f"reader interest {r['interest']:+.0f} pts vs typical")
        if r["news_up"]:
            why.append(f"business news up ({r['news_prev']} → {r['news_90']} in 90 days)")
        why.append(f"{r['deals']} deal headlines, 12m" + (f" (${r['raised']:,.0f}M stated)" if r["raised"] else ""))
        why.append(f"{r['companies']} companies, {r['entrants']} new")
        if demand_up and r["deals"] <= 1 and r["raised"] < 10 and r["companies"] <= med_cos:
            zone = "space"
        elif demand_up and funded:
            zone = "hot"
        elif r["entrants"] >= 2 and r["deals"] <= 2:
            zone = "emerging"
        elif crowded and funded:
            zone = "crowded"
        elif r["label"] == "Cooling" and r["deals"] <= 1:
            zone = "cooling"
        else:
            zone = "steady"
        r["zone"], r["why"] = zone, why
    return None


ZONES = [("space", "White space", "Demand is rising (reader interest above typical or business news growing) while capital and "
          "competition are thin: at most one deal headline and under US$10M stated in 12 months, and no more companies "
          "than the typical product."),
         ("emerging", "Emerging", "Two or more brands the news calls new in 12 months, but no more than two deal headlines yet."),
         ("hot", "Hot and funded", "Rising demand and active capital: three or more deal headlines or US$25M+ stated in 12 months."),
         ("crowded", "Crowded and funded", "Among the 25% of products with the most companies, with active capital, but demand "
          "not rising faster than typical."),
         ("cooling", "Cooling", "Reader interest falling faster than typical and little deal activity."),
         ("steady", "Steady", "None of the above.")]
ZONE_NAMES = {k: n for k, n, _ in ZONES}


def opportunities_page(b, data, L, R, rows, updated) -> str:
    classify(rows)
    by_zone = defaultdict(list)
    for r in rows.values():
        by_zone[r["zone"]].append(r)
    tiles = b.tiles([(f"{len(by_zone[k]):,}", n, "") for k, n, _ in ZONES[:5]])
    cards = ""
    for k, n, rule in ZONES[:4]:
        items = sorted(by_zone[k], key=lambda r: -(r["heat"] or 0))[:12]
        lis = "".join(f'<li><a href="product/{E(r["id"])}.html"><b>{E(r["name"])}</b></a> '
                      f'<span class="muted small">· {E(_ind_name(data, r["industry"]))} · {E("; ".join(r["why"][:2]))}</span></li>'
                      for r in items)
        cards += section("space" if k == "space" else "radar" if k == "hot" else "crowded" if k == "crowded" else "opps",
                         f"{n} ({len(by_zone[k])})", f'<ul class="plain">{lis or "<li class=muted>None right now.</li>"}</ul>', E(rule))
    trs = ""
    for r in sorted(rows.values(), key=lambda r: -(r["heat"] or 0)):
        interest = "–" if r["interest"] is None else f'{r["interest"]:+.0f}'
        raised = f'${r["raised"]:,.0f}M' if r["raised"] else "–"
        trs += (f'<tr data-ind="{E(r["industry"])}" data-zone="{r["zone"]}" data-deals="{r["deals"]}" data-cos="{r["companies"]}" '
                f'data-papers="{r["papers"]}">'
                f'<td><a href="product/{E(r["id"])}.html">{E(r["name"])}</a></td><td>{E(_ind_name(data, r["industry"]))}</td>'
                f'<td><span class="tag zone-{r["zone"]}">{E(ZONE_NAMES[r["zone"]])}</span></td>'
                f'<td class="num" data-v="{r["heat"] if r["heat"] is not None else -1}">{r["heat"] if r["heat"] is not None else "–"}</td>'
                f'<td class="num" data-v="{r["interest"] if r["interest"] is not None else -999}">'
                f'{interest}</td>'
                f'<td class="num">{r["news_90"]}</td><td class="num">{r["deals"]}</td>'
                f'<td class="num" data-v="{r["raised"]:.1f}">{raised}</td>'
                f'<td class="num">{r["entrants"]}</td><td class="num">{r["companies"]}</td><td class="num">{r["papers"]}</td>'
                f'<td class="small">{E("; ".join(r["why"]))}</td></tr>')
    zone_opts = "".join(f'<option value="{k}">{E(n)} ({len(by_zone[k])})</option>' for k, n, _ in ZONES)
    form = (f'<form class="screen" data-for="radar" data-noun="products" autocomplete="off">'
            f'<label>Search<input type="search" data-f="q" data-op="text" placeholder="product or industry"></label>'
            f'<label>Industry<select data-f="ind"><option value="">All industries</option>{_ind_opts(data, [r["industry"] for r in rows.values()])}</select></label>'
            f'<label>Zone<select data-f="zone"><option value="">All zones</option>{zone_opts}</select></label>'
            '<label>Deal headlines, 12m<span class="pair"><input type="number" data-f="deals" data-op="min" placeholder="min">'
            '<input type="number" data-f="deals" data-op="max" placeholder="max"></span></label>'
            '<label>Companies<span class="pair"><input type="number" data-f="cos" data-op="min" placeholder="min">'
            '<input type="number" data-f="cos" data-op="max" placeholder="max"></span></label>'
            '<label class="chk"><button type="reset">Clear filters</button></label></form>')
    table = (form + _bar("products", "radar") + '<div class="scroll"><table class="data sortable screener"><thead><tr>'
             '<th data-sort="t">Product</th><th data-sort="t">Industry</th><th data-sort="t">Zone</th>'
             '<th class="num" data-sort="n">Heat</th><th class="num" data-sort="n" title="Wikipedia readers vs the typical product, points">Interest</th>'
             '<th class="num" data-sort="n">News, 90d</th><th class="num" data-sort="n">Deals, 12m</th><th class="num" data-sort="n">Raised, 12m</th>'
             '<th class="num" data-sort="n">New brands</th><th class="num" data-sort="n">Companies</th><th class="num" data-sort="n">Studies</th>'
             f'<th data-sort="t">Why</th></tr></thead><tbody id="radar">{trs}</tbody></table></div>')
    body = (f'<div class="page-head"><div><p class="eyebrow">For investors</p><h1>Opportunity radar</h1></div></div>'
            '<p class="lede">Every product placed on one map: where demand is rising but capital has not arrived yet (white '
            'space), where new brands are appearing, where money is flowing, and where the field is already crowded. Each '
            'placement follows a stated rule and shows the signals behind it, so you can disagree with a number, not a black box.</p>'
            + tiles + cards
            + section("radar", "All products", table, "Filter by industry or zone, sort any column, download what you see.")
            + section("method", "How the zones are set",
                      "<ul class='insights'>" + "".join(f"<li><b>{E(n)}</b>: {E(rule)}</li>" for _, n, rule in ZONES)
                      + "<li>Signals: reader interest is Wikipedia readers in 12 months against the typical product; news is "
                        "business headlines in the last 90 days against the 90 before; deals are funding, M&amp;A and IPO "
                        "headlines; amounts are what headlines state (approximate, US$). Share of voice, not market share.</li></ul>"))
    return b.page("Opportunity radar", body, "", "opportunities.html", updated)


# ------------------------------------------------------------------------------------------- investors

ROUND_ORDER = ["Pre-seed", "Seed", "Pre-Series A", "Series A", "Series B", "Series C", "Series D", "Series E", "Series F",
               "Bridge", "Debt", "Pre-IPO", "IPO"]


INV_SUFFIX = {"vc", "capital", "ventures", "venture", "partners", "india", "investments", "investment", "fund", "funds",
              "advisors", "advisers", "management", "asset", "llp", "ltd", "limited", "pvt", "private", "group", "holdings", "co"}


def inv_key(name: str) -> str:
    """One key per fund family: "Sauce VC" and "Sauce", "Bertelsmann India Investments" and "Bertelsmann India"."""
    words = norm(name).split()
    while len(words) > 1 and words[-1] in INV_SUFFIX:
        words.pop()
    return " ".join(words)


def investor_index(R) -> list[dict]:
    inv = {}
    for c in R.cos.values():
        if c.get("investor") or not c["industry"]:
            continue
        for d in c["deals"]:
            if d["a"]["event"] not in FUNDING:
                continue
            names = list(dict.fromkeys(d.get("investors") or []))
            keys = []
            for n in names:
                k = inv_key(n)
                if not k or len(k) < 3 or k == inv_key(c["name"]) or k in keys:
                    continue
                keys.append(k)
                x = inv.setdefault(k, {"names": Counter(), "deals": [], "cos": {}, "inds": Counter(), "rounds": Counter(),
                                       "co": Counter(), "usd": 0.0})
                x["names"][n] += 1
                x["deals"].append((c, d))
                x["cos"][c["slug"]] = c
                x["inds"][c["industry"]] += 1
                if d.get("round"):
                    x["rounds"][d["round"]] += 1
                x["usd"] += d.get("usd_m") or 0
            for k in keys:
                inv[k]["co"].update(o for o in keys if o != k)
    out = []
    for k, x in inv.items():
        x["key"] = k
        x["name"] = max(x["names"].items(), key=lambda kv: (kv[1], len(kv[0])))[0]
        x["deals"].sort(key=lambda cd: cd[1]["a"]["published"], reverse=True)
        x["d12"] = sum(1 for _, d in x["deals"] if d["a"]["published"] >= YEAR_AGO)
        out.append(x)
    names = {x["key"]: x["name"] for x in out}
    for x in out:
        x["co_names"] = [names[k] for k, _ in x["co"].most_common(3) if k in names]
    out.sort(key=lambda x: (-len(x["deals"]), x["name"]))
    return out


def investors_page(b, data, R, updated) -> str:
    inv = investor_index(R)
    trs = ""
    for x in inv:
        last_c, last_d = x["deals"][0]
        backed = ", ".join(f'<a href="co/{E(c["slug"])}.html">{E(c["name"])}</a>' for c in list(x["cos"].values())[:4])
        trs += (f'<tr data-ind="{E(x["inds"].most_common(1)[0][0])}" data-deals="{len(x["deals"])}" data-d12="{x["d12"]}">'
                f'<td><b>{E(x["name"])}</b></td><td class="num">{len(x["deals"])}</td><td class="num">{x["d12"]}</td>'
                f'<td class="num">{len(x["cos"])}</td>'
                f'<td>{E(", ".join(_ind_name(data, i) for i, _ in x["inds"].most_common(3)))}</td>'
                f'<td>{E(", ".join(r for r, _ in x["rounds"].most_common(3)))}</td>'
                f'<td>{backed}</td>'
                f'<td>{E(", ".join(x["co_names"]))}</td>'
                f'<td data-v="{E(last_d["a"]["published"][:10])}">{E(last_d["a"]["published"][:10])}<br><span class="muted small">'
                f'{E(last_c["name"])}</span></td></tr>')
    inds = [x["inds"].most_common(1)[0][0] for x in inv]
    form = (f'<form class="screen" data-for="inv" data-noun="investors" autocomplete="off">'
            f'<label>Search<input type="search" data-f="q" data-op="text" placeholder="investor, company, industry"></label>'
            f'<label>Main industry<select data-f="ind"><option value="">All industries</option>{_ind_opts(data, inds)}</select></label>'
            '<label>Deals, all<span class="pair"><input type="number" data-f="deals" data-op="min" placeholder="min">'
            '<input type="number" data-f="deals" data-op="max" placeholder="max"></span></label>'
            '<label>Deals, 12m<span class="pair"><input type="number" data-f="d12" data-op="min" placeholder="min">'
            '<input type="number" data-f="d12" data-op="max" placeholder="max"></span></label>'
            '<label class="chk"><button type="reset">Clear filters</button></label></form>')
    by_ind = defaultdict(Counter)
    for x in inv:
        for i, n in x["inds"].items():
            by_ind[i][x["name"]] += n
    ind_rows = "".join(f'<tr><td><a href="industry/{E(i)}.html">{E(_ind_name(data, i))}</a></td>'
                       f'<td>{E(", ".join(f"{n} ({k})" for n, k in c.most_common(6)))}</td></tr>'
                       for i, c in sorted(by_ind.items(), key=lambda kv: -sum(kv[1].values())))
    body = (f'<div class="page-head"><div><p class="eyebrow">For investors and founders</p><h1>Investors</h1></div></div>'
            '<p class="lede">Every investor named in an Indian funding headline for a consumer or fintech company: how many '
            'deals, which companies, which industries and rounds, and who they invest alongside. Use it to see who is active in '
            'a space, find co-investors, or build a list of funds to pitch.</p>'
            + b.tiles([(f"{len(inv):,}", "investors named", ""), (f"{sum(1 for x in inv if x['d12']):,}", "active in the last 12 months", ""),
                       (f"{sum(len(x['deals']) for x in inv):,}", "investor-deal links", "")])
            + section("investors", "Most active by industry", f'<div class="scroll"><table class="data plain"><thead><tr><th>Industry</th>'
                      f'<th>Investors named most often (deals)</th></tr></thead><tbody>{ind_rows}</tbody></table></div>')
            + section("deals", "All investors", form + _bar("investors", "inv")
                      + '<div class="scroll"><table class="data sortable screener"><thead><tr><th data-sort="t">Investor</th>'
                        '<th class="num" data-sort="n">Deals</th><th class="num" data-sort="n">Deals, 12m</th>'
                        '<th class="num" data-sort="n">Companies</th><th data-sort="t">Industries</th><th data-sort="t">Rounds</th>'
                        '<th>Companies backed</th><th>Invests with</th><th data-sort="t">Latest</th></tr></thead>'
                        f'<tbody id="inv">{trs}</tbody></table></div>',
                      "Read by fixed rules from funding headlines (names after \"led by\", \"from\", \"backed by\" and the "
                      "names the news-naming step marks as investors). A fund named in different ways may appear twice."))
    return b.page("Investors", body, "", "investors.html", updated)


# ------------------------------------------------------------------------------------------- research gaps

def gaps_page(b, data, L, rows, updated) -> str:
    T = data.products
    prods = list(rows.values())
    rank = lambda key: {r["id"]: i / max(len(prods) - 1, 1) for i, r in enumerate(sorted(prods, key=key))}
    act = rank(lambda r: r["news_12m"] + 3 * r["deals"] + 2 * r["entrants"])
    res = rank(lambda r: r["papers"])
    for r in prods:
        r["gap_score"] = round(100 * (act[r["id"]] - res[r["id"]]))
    top = sorted(prods, key=lambda r: -r["gap_score"])
    ideas = ""
    for r in top[:30]:
        ev = r["ev"]
        miss_g = next((GROUP_NAMES[g] for g in ("small_towns", "rural", "youth", "women", "online") if ev["groups"].get(g, 0) == 0), "")
        miss_r = next((reg for reg in REGION if ev["regions"].get(reg, 0) == 0), "")
        untested = L.untested_theories(r["id"])
        th = data.theories[untested[0][0]]["name"] if untested else ""
        q = f"What drives buying of {r['name'].lower()}"
        q += f" among {miss_g.lower()}" if miss_g else ""
        q += f" in {miss_r} India" if miss_r else ""
        q += "?"
        ideas += (f'<li><a href="product/{E(r["id"])}.html#evidence"><b>{E(r["name"])}</b></a> '
                  f'<span class="muted small">· {r["papers"]} studies · {r["news_12m"]} news stories and {r["deals"]} deals in 12 months</span>'
                  f'<br>{E(q)}' + (f' <span class="muted">Lens to try: <a href="theory/{E(untested[0][0])}.html">{E(th)}</a>.</span>' if th else "")
                  + (" <span class='muted'>No experiment yet: a choice experiment or A/B test would be new evidence.</span>"
                     if ev["causal"] == 0 else "") + '</li>')
    trs = "".join(
        f'<tr data-ind="{E(r["industry"])}" data-papers="{r["papers"]}" data-gap="{r["gap_score"]}">'
        f'<td><a href="product/{E(r["id"])}.html#evidence">{E(r["name"])}</a></td><td>{E(_ind_name(data, r["industry"]))}</td>'
        f'<td class="num">{r["gap_score"]}</td><td class="num">{r["papers"]}</td><td class="num">{r["ev"]["causal"]}</td>'
        f'<td class="num" data-v="{r["ev"]["median_n"] or 0}">{r["ev"]["median_n"] or "–"}</td>'
        f'<td class="num">{r["news_12m"]}</td><td class="num">{r["deals"]}</td>'
        f'<td class="small">{E(" ".join(r["gaps"][:3]))}</td></tr>' for r in top)
    form = (f'<form class="screen" data-for="gaps" data-noun="products" autocomplete="off">'
            f'<label>Search<input type="search" data-f="q" data-op="text" placeholder="product, industry, gap"></label>'
            f'<label>Industry<select data-f="ind"><option value="">All industries</option>{_ind_opts(data, [r["industry"] for r in prods])}</select></label>'
            '<label>Studies<span class="pair"><input type="number" data-f="papers" data-op="min" placeholder="min">'
            '<input type="number" data-f="papers" data-op="max" placeholder="max"></span></label>'
            '<label>Gap score<span class="pair"><input type="number" data-f="gap" data-op="min" placeholder="min">'
            '<input type="number" data-f="gap" data-op="max" placeholder="max"></span></label>'
            '<label class="chk"><button type="reset">Clear filters</button></label></form>')
    allp = summarise(list(data.papers.values()))
    meth = "".join(f'<tr><td>{E(METHOD_NAMES[k])}</td><td class="num">{n:,}</td><td class="num">{100 * n / max(allp["papers"], 1):.0f}%</td></tr>'
                   for k, n in allp["methods"].most_common())
    reg = "".join(f'<tr><td>{E(k)}</td><td class="num">{n:,}</td></tr>' for k, n in allp["regions"].most_common())
    grp = "".join(f'<tr><td>{E(GROUP_NAMES[k])}</td><td class="num">{n:,}</td></tr>' for k, n in allp["groups"].most_common())
    no_research = [r for r in prods if r["papers"] == 0]
    body = (f'<div class="page-head"><div><p class="eyebrow">For students and researchers</p><h1>Research gaps and thesis ideas</h1></div></div>'
            '<p class="lede">Where Indian consumer research has not caught up with the market: products with plenty of business '
            'activity but few studies, theories never tested on a product, and the methods, places and people studies leave out. '
            'Each idea links to the evidence on the product page, with references ready for Zotero or Mendeley.</p>'
            + b.tiles([(f"{len(data.papers):,}", "studies read", ""), (f"{len(no_research):,}", "products with no Indian study yet", ""),
                       (f"{allp['methods'].get('experiment', 0):,}", "experiments in all", ""),
                       (f"{allp['with_n']:,}", "studies stating a sample size", "")])
            + section("thesis", "Thesis and paper ideas", '<ol class="ideas">' + ideas + '</ol>',
                      "The 30 products where business activity most outruns research. Each question is assembled from what the "
                      "existing studies leave out (people, region, theory, method): a starting point, not a finished design.")
            + section("gaps", "Every product: activity against evidence", form + _bar("products", "gaps")
                      + '<div class="scroll"><table class="data sortable screener"><thead><tr><th data-sort="t">Product</th>'
                        '<th data-sort="t">Industry</th><th class="num" data-sort="n" title="Business activity rank minus research rank">Gap score</th>'
                        '<th class="num" data-sort="n">Studies</th><th class="num" data-sort="n">Experiments</th>'
                        '<th class="num" data-sort="n">Typical sample</th><th class="num" data-sort="n">News, 12m</th>'
                        '<th class="num" data-sort="n">Deals, 12m</th><th>What is missing</th></tr></thead>'
                        f'<tbody id="gaps">{trs}</tbody></table></div>',
                      "Gap score: the product's rank on business activity (news, deals, new brands) minus its rank on number of "
                      "studies, from −100 to +100. High means the market is moving and research is not.")
            + section("untested", "How Indian consumer research is done", '<div class="grid2">'
                      f'<div><h3>Methods</h3><table class="data plain"><tbody>{meth}</tbody></table></div>'
                      f'<div><h3>Regions named</h3><table class="data plain"><tbody>{reg}</tbody></table>'
                      f'<h3>People studied</h3><table class="data plain"><tbody>{grp}</tbody></table></div></div>',
                      "Across every study in the database, read from abstracts by fixed rules (a study can use several methods)."))
    return b.page("Research gaps", body, "", "gaps.html", updated)


# ------------------------------------------------------------------------------------------- memo

def memo_md(t, data, L, R, row) -> str:
    """A research memo starter for one product, assembled from the page's records (Markdown)."""
    from ..drivers import drivers_for
    T = data.products
    v = T[t]
    site = "https://sainiksharvesh-byte.github.io/vc-insights/"
    out = [f"# {v['name']}: research memo starter", "",
           f"_{_ind_name(data, v['industry'])} · assembled from India Consumer & Fintech Insights ({site}product/{t}.html). "
           "Every line comes from a record on that page; check sources before relying on a figure._", ""]
    out += ["## Snapshot", "",
            f"- Momentum: {row['label']}; heat {row['heat'] if row['heat'] is not None else 'n/a'} (0-100 rank across products)",
            f"- Radar zone: {ZONE_NAMES.get(row.get('zone', 'steady'))}",
            f"- Business news, 12 months: {row['news_12m']}; deal headlines: {row['deals']}"
            + (f" (US${row['raised']:,.0f}M stated)" if row["raised"] else ""),
            f"- Companies tracked: {row['companies']}; brands called new in 12 months: {row['entrants']}",
            f"- Indian consumer studies: {row['papers']}", ""]
    players = L.players(t, 10)
    if players:
        out += ["## Who leads the conversation (share of voice, not market share)", ""]
        out += [f"- {p['name']}{' (' + p['parent'] + ')' if p['parent'] else ''}: {p['n']} headlines" for p in players]
        out.append("")
    cos = [c for c in R.by_segment.get(t, []) if not c.get("investor")]
    fin = []
    for c in cos:
        s = R.stats(c, YEAR_AGO)
        if s.get("fin_rev") or s.get("val_cr"):
            fin.append((c, s))
    if fin:
        out += ["## Comparables with stated figures", "", "| Company | Revenue (₹ cr) | FY | Profit/loss (₹ cr) | Valuation (₹ cr) |",
                "|---|---|---|---|---|"]
        for c, s in sorted(fin, key=lambda x: -(x[1].get("fin_rev") or 0))[:15]:
            pl = s.get("fin_pl")
            pl = f"{pl[1]:,.0f} ({pl[0]})" if pl else ""
            rev = f"{s['fin_rev']:,.0f}" if s.get("fin_rev") else ""
            out.append(f"| {c['name']} | {rev} | {s.get('fin_fy') or ''} | {pl} "
                       f"| {round(s['val_cr']) if s.get('val_cr') else ''} |")
        out.append("")
    deals = L.deals(t)
    if deals:
        out += ["## Deals in the last 12 months", ""]
        out += [f"- {a['published'][:10]}: {a['title']} ({a['source']})" for a in deals[:15]]
        out.append("")
    ents = L.entrants(t)
    if ents:
        out += ["## New entrants", ""] + [f"- {e['name']} ({e['article']['published'][:7]})" for e in ents[:12]] + [""]
    drv = drivers_for(L.papers[t])
    if drv:
        out += ["## What drives buying (Indian studies)", ""]
        out += [f"- {d['name']}: {d['papers']} studies" for d in drv[:8]] + [""]
    ev = row["ev"]
    out += ["## Strength of the evidence", "",
            f"- {ev['papers']} studies; {ev['quant']} quantitative; {ev['causal']} experiments or choice studies",
            f"- Typical sample: {ev['median_n'] or 'not stated'}; regions named: "
            + (", ".join(f"{k} ({n})" for k, n in ev["regions"].most_common()) or "none"), ""]
    if row["gaps"]:
        out += ["## Open questions", ""] + [f"- {g}" for g in row["gaps"]] + [""]
    regs = [a for a in L.articles.get(t, []) if a["event"] == "regulation"][:8]
    if regs:
        out += ["## Regulation to watch", ""] + [f"- {a['published'][:10]}: {a['title']}" for a in regs] + [""]
    alts = [T[a]["name"] for a in v.get("alt", []) if a in T]
    if alts:
        out += ["## Substitutes competing for the same need", "", "- " + ", ".join(alts), ""]
    out += ["## Questions for diligence", "",
            "- What share of sales comes through quick commerce, marketplaces, modern trade and general trade?",
            "- Repeat rate and cohort retention by channel; contribution margin after delivery and returns.",
            "- Pricing power against the leaders above; dependence on discounts.",
            "- Which of the buying drivers above does the company win on, and what evidence does it have?", ""]
    return "\n".join(out)


# ------------------------------------------------------------------------------------------- watchlist

def watchlist_page(b, updated) -> str:
    body = ('<div class="page-head"><div><p class="eyebrow">Yours</p><h1>Watchlist</h1></div></div>'
            '<p class="lede">Products and companies you starred with ☆ Watch. The list is kept in this browser only: nothing '
            'is sent anywhere. Export it to move it to another device or share it with your team.</p>'
            '<section id="watch"><div id="watchlist"><p class="muted">Nothing starred yet. Open any product or company and '
            'press ☆ Watch.</p></div><div class="screen-bar"><button type="button" id="wl-export">Export list</button>'
            '<label class="cta ghost small-btn">Import list<input type="file" id="wl-import" accept="application/json" hidden></label>'
            '<button type="button" id="wl-clear">Clear all</button></div></section>')
    return b.page("Watchlist", body, "", "watchlist.html", updated)


# ------------------------------------------------------------------------------------------- all

def write_all(b, data, out, updated) -> dict:
    L, R = data.links, data.registry
    rows = product_rows(data, L, R)
    classify(rows)
    (out / "opportunities.html").write_text(opportunities_page(b, data, L, R, rows, updated), encoding="utf-8")
    (out / "investors.html").write_text(investors_page(b, data, R, updated), encoding="utf-8")
    (out / "gaps.html").write_text(gaps_page(b, data, L, rows, updated), encoding="utf-8")
    (out / "watchlist.html").write_text(watchlist_page(b, updated), encoding="utf-8")
    for t, v in data.products.items():
        papers = L.papers[t]
        if papers:
            (out / f"product/{t}.bib").write_text(bibtex(papers), encoding="utf-8")
            (out / f"product/{t}.ris").write_text(ris(papers), encoding="utf-8")
        if t in rows:
            (out / f"product/{t}-memo.md").write_text(memo_md(t, data, L, R, rows[t]), encoding="utf-8")
    return {"zones": Counter(r["zone"] for r in rows.values())}
