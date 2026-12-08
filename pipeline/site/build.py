"""Build the website (static HTML) from data/insights.db into site/.

  python -m pipeline.site.build            # writes site/
  python -m http.server 8000 -d site       # look at it locally

Pages: home, companies (one page each), industries (one page each), insights library,
IPO pipeline, method. Every number links to the PDF page it was read from.
Numbers whose unit or period the checks could not confirm are kept out of tables and
charts and listed under "Needs review" instead.
"""
from __future__ import annotations

import html
import json
import re
import shutil
import sys
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone

NOW_YEAR = datetime.now(timezone.utc).year
from pathlib import Path

from ..config import DB_PATH, ROOT, load_industries, load_products, load_theories
from .charts import bar_chart, hbar_chart, line_chart, sparkline, heat_table
from .icons import icon, industry_icon

OUT = ROOT / "site"
ASSETS = Path(__file__).parent / "assets"
E = html.escape


def _asset_version() -> str:
    """Short hash of the CSS/JS files. Added to their links (style.css?v=...) so browsers fetch the new
    files after every design change instead of mixing a cached old stylesheet with new pages."""
    import hashlib
    h = hashlib.sha1()
    for f in sorted(ASSETS.glob("*")):
        if f.is_file():
            h.update(f.read_bytes())
    return h.hexdigest()[:10]


V = _asset_version()

SECTOR_NAMES = {"fintech": "Fintech", "d2c": "D2C brands", "consumer_brand": "Consumer brands",
                "consumer_services": "Consumer services", "b2b_manufacturing": "B2B manufacturing",
                "b2b_services": "B2B services", "energy_infrastructure": "Energy & infrastructure",
                "other": "Other"}
KIND_NAMES = {"consumer_behaviour": "Consumer behaviour", "trend": "Trends", "growth_driver": "Growth drivers",
              "challenge": "Challenges", "competition": "Competition", "business_model": "Business models",
              "regulation": "Regulation"}
KIND_ORDER = list(KIND_NAMES)
METRIC_NAMES = {
    "revenue_from_operations": "Revenue from operations", "total_income": "Total income",
    "revenue_growth": "Revenue growth", "gross_margin": "Gross margin", "ebitda": "EBITDA",
    "ebitda_margin": "EBITDA margin", "pat": "Profit after tax", "pat_margin": "PAT margin",
    "roce": "ROCE", "roe": "ROE", "eps": "EPS", "pe_ratio": "P/E", "return_on_net_worth": "Return on net worth",
    "nav_per_share": "NAV per share", "ev_to_ebitda": "EV/EBITDA", "price_to_sales": "Price/sales",
    "gmv": "GMV", "number_of_customers": "Customers", "repeat_customer_rate": "Repeat customer rate",
    "average_order_value": "Average order value", "customer_acquisition_cost": "Customer acquisition cost",
    "marketing_spend_pct_revenue": "Marketing spend % revenue", "contribution_margin": "Contribution margin",
    "number_of_stores": "Stores", "same_store_sales_growth": "Same-store sales growth",
    "online_revenue_share": "Online revenue share", "aum": "AUM", "loan_book": "Loan book",
    "disbursements": "Disbursements", "gnpa": "GNPA", "nnpa": "NNPA", "net_interest_margin": "Net interest margin",
    "tpv": "TPV", "take_rate": "Take rate", "number_of_merchants": "Merchants",
    "number_of_transactions": "Transactions", "market_size": "Market size", "market_cagr": "CAGR",
    "market_share": "Market share", "penetration": "Penetration", "segment_size": "Segment size",
    "per_capita_spend": "Per-capita spend",
}
METRIC_ORDER = list(METRIC_NAMES)


# ----------------------------------------------------------------- formatting

def fmt_value(v, unit: str, short: bool = False) -> str:
    if v is None:
        return "–"
    a = abs(v)
    sign = "−" if v < 0 else ""
    if unit == "INR crore":
        if a >= 100000:
            return f"{sign}₹{a / 100000:,.{0 if short else 2}f} lakh cr"
        return f"{sign}₹{a:,.0f} cr" if a >= 1000 or short else f"{sign}₹{a:,.1f} cr"
    if unit == "INR":
        return f"{sign}₹{a:,.0f}" if a >= 1000 else f"{sign}₹{a:,.2f}"
    if unit == "percent":
        return f"{v:.0f}%" if short and (a >= 10 or v == int(v)) else f"{v:.1f}%"
    if unit == "million (count)":
        return f"{v / 1000:,.2f} bn" if a >= 1000 else f"{v:,.1f} mn"
    if unit == "billion (count)":
        return f"{v:,.2f} bn"
    if unit == "lakh (count)":
        return f"{v:,.1f} lakh"
    if unit == "crore (count)":
        return f"{v:,.2f} crore"
    if unit == "count":
        return f"{v:,.0f}"
    if unit == "times":
        return f"{v:,.1f}x"
    if unit == "days":
        return f"{v:,.0f} days"
    if unit in ("USD million", "USD billion"):
        return f"${v:,.1f} {'mn' if unit.endswith('million') else 'bn'}"
    if unit == "million transactions":
        return f"{v / 1000:,.1f} bn" if a >= 1000 else f"{v:,.0f} mn"
    return f"{v:,.2f} {unit}"


def fmt_for(unit: str):
    return lambda v, short=False: fmt_value(v, unit, short)


def period_key(p: str) -> float:
    m = re.fullmatch(r"FY(\d{4})-(\d{2})", p)
    if m:
        return int(m.group(1)) + 1 - 0.01
    m = re.fullmatch(r"(FY|CY)(\d{4})-Q([1-4])", p)
    if m:
        base = int(m.group(2)) - (1 if m.group(1) == "FY" else 0)
        return base + 0.25 * int(m.group(3)) - (0 if m.group(1) == "FY" else 0.25)
    m = re.search(r"(\d{4})-(\d{2})", p)
    if m:
        return int(m.group(1)) + int(m.group(2)) / 12
    m = re.search(r"(\d{4})(?!.*\d{4})", p)
    return float(m.group(1)) if m else 0.0


MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
ANNUAL = {"fiscal_year", "calendar_year"}


def period_label(p: str) -> str:
    m = re.fullmatch(r"FY\d{4}-(\d{2})", p)
    if m:
        return f"FY{m.group(1)}"
    m = re.fullmatch(r"(FY|CY)\d{2}(\d{2})-Q([1-4])", p)
    if m:
        return f"Q{m.group(3)} {m.group(1)}{m.group(2)}"
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", p)
    if m:
        return f"{int(m.group(3))} {MONTHS[int(m.group(2)) - 1]} {m.group(1)[2:]}"
    m = re.fullmatch(r"(\d)M to (\d{4})-(\d{2})", p)
    if m:
        mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][int(m.group(3)) - 1]
        return f"{m.group(1)}M to {mon} {m.group(2)[2:]}"
    m = re.fullmatch(r"FY(\d{4})-FY(\d{4})", p)
    if m:
        return f"FY{m.group(1)[2:]}–{m.group(2)[2:]}"
    m = re.fullmatch(r"CY(\d{4})-CY(\d{4})", p)
    if m:
        return f"CY{m.group(1)[2:]}–{m.group(2)[2:]}"
    return p


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60]


def metric_name(key: str, label: str | None = None) -> str:
    if key in METRIC_NAMES:
        return METRIC_NAMES[key]
    if label:
        return label.strip()[:70]
    return key.split(":", 1)[-1].replace("_", " ").capitalize()


def metric_sort(key: str) -> tuple:
    return (METRIC_ORDER.index(key) if key in METRIC_ORDER else 999, key)


# ----------------------------------------------------------------- data

class Data:
    def __init__(self, db_path: Path):
        c = sqlite3.connect(db_path)
        c.row_factory = sqlite3.Row
        self.industries = load_industries()
        self.docs = [dict(r) for r in c.execute("SELECT * FROM documents WHERE source_id='sebi_drhp' "
                                                 "ORDER BY published_date DESC, id DESC")]
        for d in self.docs:
            d["profile"] = json.loads(d["profile"]) if d.get("profile") else None
            d["slug"] = slugify(d["company"] or f"filing-{d['id']}")
        self.facts = []
        for r in c.execute("SELECT * FROM facts"):
            f = dict(r)
            raw = json.loads(f["raw"]) if f["raw"] else {}
            f["label"] = raw.get("metric_label") if isinstance(raw, dict) else None
            f["quote"] = raw.get("quote") if isinstance(raw, dict) else None
            f["check"] = raw.get("check", "") if isinstance(raw, dict) else ""
            f["trusted"] = f["unit"] != "unclear" and f["period_type"] != "as_written"
            self.facts.append(f)
        self.claims = [dict(r) for r in c.execute("SELECT * FROM claims ORDER BY kind, CAST(page AS INT)")]
        self.extracted = [d for d in self.docs if d["status"] == "extracted"]
        self.by_id = {d["id"]: d for d in self.docs}
        self.upi = [f for f in self.facts if f["entity"] == "UPI" and f["period_type"] == "fiscal_year"]
        # research database
        self.products = load_products()
        self.theories = load_theories()
        from .. import filestore
        self.topic_files = filestore.load_topics()
        self.papers = filestore.load_papers()
        self.articles = filestore.load_articles()
        self.names = filestore.load_names()
        from ..collectors.interest import load_all as load_interest
        from ..extract.summaries import load_all as load_summaries
        from ..collectors.theory_papers import load_all as load_theory_files
        from ..products import theories_in, theories_version
        self.theory_files = load_theory_files()
        v = theories_version()
        for p in self.papers.values():           # papers tagged before the theory list changed: tag again
            if p.get("theories_v") != v:
                p["theories"] = theories_in(p["title"] + " " + (p.get("abstract") or ""))
        self.interest = load_interest()
        self.summaries = load_summaries()
        self.paper_links = {t: f.get("papers", []) for t, f in self.topic_files.items()}

    def doc_facts(self, doc_id, stype=None, trusted=True):
        return [f for f in self.facts if f["document_id"] == doc_id and f["method"].startswith("llm:")
                and (stype is None or f["subject_type"] == stype) and (f["trusted"] or not trusted)]

    def series(self, doc_id, metric, annual=True):
        pts = [(f["period"], f["value"], f) for f in self.doc_facts(doc_id, "company")
               if f["metric"] == metric and (f["period_type"] == "fiscal_year" or not annual)]
        best = {}
        for p, v, f in pts:
            best.setdefault(p, (v, f))
        return sorted(((p, v, f) for p, (v, f) in best.items()), key=lambda t: period_key(t[0]))


# ----------------------------------------------------------------- page shell

NAV = [("index.html", "Overview"), ("explore.html", "Explore"), ("industries.html", "Industries"),
       ("companies.html", "Companies"), ("investors.html", "Investors"), ("deals.html", "Deals"),
       ("opportunities.html", "Radar"), ("gaps.html", "Research gaps"), ("theories.html", "Theories"),
       ("about.html", "About"), ("watchlist.html", "★ Watchlist")]


def page(title: str, body: str, root: str = "", active: str = "", updated: str = "") -> str:
    nav = "".join(f'<a href="{root}{h}"{" class=on" if h == active else ""}>{E(t)}</a>' for h, t in NAV)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(title)} · India Consumer & Fintech Insights</title>
<meta name="theme-color" content="#ffffff">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap">
<link rel="stylesheet" href="{root}assets/style.css?v={V}"></head>
<body><header class="top"><div class="wrap"><a class="brand" href="{root}index.html"><span class="mark"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="#fff" stroke-width="2.2">
<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/></svg></span><span>India Consumer &amp; Fintech Insights<small>Research database for investors</small></span></a>
<nav>{nav}</nav></div></header>
<main class="wrap">{body}</main>
<footer class="wrap"><p>Every item links to its source: research papers (OpenAlex), news headlines (Google News), IPO filings
(SEBI) and government data. Numbers from filings are checked against the page they came from. Updated {E(updated)} ·
<a href="{root}method.html">How this works</a> · <a href="{root}about.html">About this tool</a> ·
<a href="{root}insights.html">Filing insights</a> · <a href="{root}pipeline.html">IPO pipeline</a> ·
<a href="{root}watchlist.html">Your watchlist</a></p></footer>
<div id="tip" role="tooltip"></div><script src="{root}assets/site.js?v={V}"></script></body></html>"""


def src_link(doc, pg, root="", text=None) -> str:
    if not doc or not doc.get("file_url") or not pg:
        return E(text or f"p{pg}")
    return f'<a class="src" href="{E(doc["file_url"])}#page={E(str(pg))}" target="_blank" rel="noopener">{E(text or "p" + str(pg))}</a>'


def tiles(items: list[tuple[str, str, str]]) -> str:
    return '<div class="tiles">' + "".join(
        f'<div class="tile"><div class="tv">{E(v)}</div><div class="tl">{E(l)}</div>'
        f'{f"<div class=ts>{s}</div>" if s else ""}</div>' for v, l, s in items) + "</div>"


def claims_html(claims, data: Data, root="", show_company=False) -> str:
    by_kind = defaultdict(list)
    for c in claims:
        by_kind[c["kind"]].append(c)
    out = []
    for k in KIND_ORDER:
        if not by_kind.get(k):
            continue
        items = []
        for c in by_kind[k]:
            d = data.by_id.get(c["document_id"])
            who = (f' · <a href="{root}company/{d["slug"]}.html">{E(d["company"])}</a>' if show_company and d else "")
            items.append(f'<li><span class="subj">{E(c["subject"])}</span> {E(c["statement"])}'
                         f'<details><summary>Source{who} · {src_link(d, c["page"], root, "page " + str(c["page"]))}</summary>'
                         f'<blockquote>“{E(c["quote"])}”</blockquote></details></li>')
        out.append(f'<h3>{E(KIND_NAMES.get(k, k))} <small>{len(by_kind[k])}</small></h3><ul class="claims">{"".join(items)}</ul>')
    return "".join(out)


def facts_table(facts, data: Data, root="", rows_by="metric", max_periods=6, who="Company") -> str:
    """Rows = metric (or entity+metric), columns = most recent periods; each cell links to its page."""
    grid, labels, periods = defaultdict(dict), {}, set()
    for f in facts:
        row = (f["entity"], f["metric"]) if rows_by == "entity" else f["metric"]
        grid[row].setdefault(f["period"], f)
        labels.setdefault(row, f["label"])
        periods.add(f["period"])
    cols = sorted(periods, key=period_key)[-max_periods:]
    if not cols:
        return ""
    rows = sorted(grid, key=lambda r: (r[0], metric_sort(r[1])) if rows_by == "entity" else metric_sort(r))
    head = "".join(f"<th>{E(period_label(p))}</th>" for p in cols)
    first = f"<th>{E(who)}</th><th>Metric</th>" if rows_by == "entity" else "<th>Metric</th>"
    body = []
    for r in rows:
        cells = []
        if not any(p in grid[r] for p in cols):
            continue
        for p in cols:
            f = grid[r].get(p)
            if f:
                d = data.by_id.get(f["document_id"])
                tip = E(f'{f["label"] or ""} — page {f["page"]}')
                cells.append(f'<td class="num"><a class="src" title="{tip}" href="{E(d["file_url"]) if d and d.get("file_url") else "#"}'
                             f'#page={E(str(f["page"]))}" target="_blank" rel="noopener">{E(fmt_value(f["value"], f["unit"]))}</a></td>')
            else:
                cells.append('<td class="num muted">–</td>')
        name = metric_name(r[1] if rows_by == "entity" else r, labels[r])
        lead = f"<td>{E(r[0])}</td><td>{E(name)}</td>" if rows_by == "entity" else f"<td>{E(name)}</td>"
        body.append(f"<tr>{lead}{''.join(cells)}</tr>")
    return f'<div class="scroll"><table class="data"><thead><tr>{first}{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


def needs_review(facts, data, root="") -> str:
    bad = [f for f in facts if not f["trusted"]]
    if not bad:
        return ""
    rows = "".join(
        f'<tr><td>{E(f["entity"])}</td><td>{E(metric_name(f["metric"], f["label"]))}</td>'
        f'<td class="num">{E(f"{f["value"]:,.2f}")}</td><td>{E(f["period"])}</td>'
        f'<td>{E("unit unclear" if f["unit"] == "unclear" else "period unclear")}</td>'
        f'<td>{src_link(data.by_id.get(f["document_id"]), f["page"], root)}</td></tr>' for f in bad)
    return (f'<details class="review"><summary>Needs review: {len(bad)} numbers whose unit or period could not be confirmed</summary>'
            f'<p class="muted">The number is printed on the page, but the reader could not tell its unit or time period with confidence, '
            f'so it is kept out of the tables and charts above.</p>'
            f'<div class="scroll"><table class="data"><thead><tr><th>Subject</th><th>Metric</th><th>Value as read</th>'
            f'<th>Period</th><th>Problem</th><th>Source</th></tr></thead><tbody>{rows}</tbody></table></div></details>')


# ----------------------------------------------------------------- pages

def headline(data: Data, d) -> list[tuple[str, str, str]]:
    out = []
    for metric in ("revenue_from_operations", "ebitda_margin", "pat_margin", "tpv", "gmv", "ebitda", "pat",
                   "gross_margin", "aum"):
        s = data.series(d["id"], metric)
        if s and len(out) < 4:
            p, v, f = s[-1]
            out.append((fmt_value(v, f["unit"]), f"{METRIC_NAMES[metric]}, {period_label(p)}",
                        src_link(d, f["page"], "../", "source")))
    return out


def company_page(data: Data, d, updated) -> str:
    ind = data.industries.get(d["industry"] or "", {})
    prof = d["profile"] or {}
    parts = [f'<p class="crumb"><a href="../companies.html">Companies</a> / '
             f'<a href="../industry/{E(d["industry"] or "other")}.html">{E(ind.get("name", "Unclassified"))}</a></p>',
             f'<h1>{E(d["company"])}</h1>',
             f'<p class="lede">{E(prof.get("sub_segment") or "")}{" · " if prof.get("sub_segment") else ""}'
             f'{E(SECTOR_NAMES.get(d["sector"], d["sector"] or ""))} · {E(d["doc_type"] or "")} filed {E(d["published_date"] or "")}</p>']
    h = headline(data, d)
    if h:
        parts.append(tiles(h))

    # Business model
    if prof:
        models = ", ".join(m.replace("_", " ") for m in prof.get("business_models", []))
        parts.append('<section><h2>Business model</h2><div class="cols">'
                     f'<div><p>{E(prof.get("how_it_makes_money", ""))}</p>'
                     f'<p class="muted">Models: {E(models)}</p></div><div><dl>'
                     f'<dt>Revenue streams</dt><dd>{E("; ".join(prof.get("revenue_streams", [])) or "–")}</dd>'
                     f'<dt>Sales channels</dt><dd>{E("; ".join(prof.get("sales_channels", [])) or "–")}</dd>'
                     f'<dt>Customers</dt><dd>{E(prof.get("target_customers", "") or "–")}</dd>'
                     f'</dl></div></div><p class="muted">From pages '
                     + ", ".join(src_link(d, p, "../", str(p)) for p in prof.get("pages", [])) + '</p></section>')
    elif d.get("summary"):
        parts.append(f'<section><h2>What it does</h2><p>{E(d["summary"])}</p></section>')

    # Financial charts
    charts = []
    rev = data.series(d["id"], "revenue_from_operations")
    if len(rev) >= 2:
        charts.append(bar_chart([(period_label(p), v) for p, v, _ in rev], fmt_for("INR crore"),
                                "Revenue from operations", "₹ crore, fiscal years"))
    margins = {METRIC_NAMES[m]: [(period_label(p), v) for p, v, _ in data.series(d["id"], m)]
               for m in ("gross_margin", "ebitda_margin", "pat_margin")}
    margins = {k: v for k, v in margins.items() if len(v) >= 2}
    if margins:
        charts.append(line_chart(margins, fmt_for("percent"), "Margins", "% of revenue, fiscal years"))
    if charts:
        parts.append(f'<section><h2>Financials</h2><div class="grid2">{"".join(charts)}</div></section>')

    co = data.doc_facts(d["id"], "company")
    annual = [f for f in co if f["period_type"] in ANNUAL]
    interim = [f for f in co if f["period_type"] not in ANNUAL and f["period_type"] != "range"]
    if co:
        parts.append('<section><h2>Key numbers and unit economics</h2>'
                     '<p class="muted">Click any number to open the filing at that page.</p>'
                     + (f'<h3>Full years</h3>{facts_table(annual, data, "../", max_periods=4)}' if annual else "")
                     + (f'<h3>Latest quarters and part-years</h3>{facts_table(interim, data, "../", max_periods=4)}'
                        if interim else "")
                     + '</section>')

    peers = data.doc_facts(d["id"], "peer")
    named = prof.get("competitors_named", [])
    if peers or named:
        # the company's own figures for the same measures, so it sits in the comparison
        own = [f for f in co if f["metric"] in {p["metric"] for p in peers}]
        parts.append('<section><h2>Competitors</h2>'
                     + (f'<p>Named in the filing: {E(", ".join(named))}</p>' if named else "")
                     + (facts_table(own + peers, data, "../", rows_by="entity") if peers else "")
                     + '</section>')

    market = data.doc_facts(d["id"], "market")
    if market:
        cagr = sorted([f for f in market if f["metric"] == "market_cagr" and f["period_type"] == "range"],
                      key=lambda f: -f["value"])
        seen, pts = set(), []
        for f in cagr:
            key = (f["entity"], f["period"])
            if key not in seen:
                seen.add(key)
                pts.append((f"{f['entity']} ({period_label(f['period'])})", f["value"], f"page {f['page']}"))
        chart = hbar_chart(pts[:12], fmt_for("percent"), "Market growth (CAGR)",
                           "as stated in the industry report; forecasts included") if pts else ""
        rest = [f for f in market if f["metric"] != "market_cagr"]
        parts.append('<section><h2>Market</h2>' + chart
                     + (facts_table(rest, data, "../", rows_by="entity", who="Market or segment") if rest else "") + '</section>')

    cl = [c for c in data.claims if c["document_id"] == d["id"]]
    if cl:
        parts.append(f'<section><h2>Consumers, trends and drivers</h2>'
                     f'<p class="muted">From the industry report in the filing. Each point keeps the sentence it came from.</p>'
                     f'{claims_html(cl, data, "../")}</section>')

    parts.append(needs_review(data.doc_facts(d["id"], trusted=False), data, "../"))
    parts.append(f'<section><h2>Source</h2><p>{src_link(d, 1, "../", "Open the full filing (PDF)")} · '
                 f'<a href="{E(d["url"])}" target="_blank" rel="noopener">SEBI listing</a></p></section>')
    return page(d["company"], "".join(parts), "../", "companies.html", updated)


def industry_page(data: Data, ind_id, ind, docs, updated) -> str:
    ids = {d["id"] for d in docs}
    prods = [pid for pid, p in data.products.items() if p["industry"] == ind_id and p["kind"] == "category"]
    n_papers = len({x for pid, p in data.products.items() if p["industry"] == ind_id
                    for x in data.paper_links.get(pid, [])})
    parts = [f'<p class="crumb"><a href="../explore.html">Explore</a> / <a href="../industries.html">Industries</a></p>'
             f'<div class="page-head">{industry_icon(ind_id, "xl")}<h1>{E(ind["name"])}</h1></div>',
             f'<p class="lede">{E(SECTOR_NAMES.get(ind["sector"], ind["sector"]))} · {len(prods)} products · '
             f'{n_papers} research papers · {len(docs)} compan{"y" if len(docs) == 1 else "ies"} with filings analysed</p>']
    R = getattr(data, "registry", None)
    if R is not None and R.by_industry.get(ind_id):
        from .companies import table as co_table
        from .research import YEAR_AGO
        cos = R.by_industry[ind_id]
        parts.append(f'<section id="companies"><h2>{icon("building", "blue")}Companies ({len(cos)})</h2>'
                     '<p class="muted">Every company placed in this industry, from Wikidata and Indian business news. '
                     'Click a column to sort; open a company for its profile.</p>'
                     '<div class="filters"><input class="lf" data-for="ct" type="search" placeholder="Filter companies"></div>'
                     + co_table(sys.modules[__name__], R, cos, "../", YEAR_AGO) + '</section>')
    if prods:
        pc = []
        for cid in prods:
            c = data.products[cid]
            links = ", ".join(f'<a href="../product/{p}.html">{E(data.products[p]["name"])}</a>' for p in c["products"])
            pc.append(f'<div class="card">{industry_icon(ind_id, "sm")}<a class="ct" href="../product/{cid}.html">{E(c["name"])}</a>'
                      f'<p>{links}</p></div>')
        parts.append(f'<section><h2>{icon("grid", "blue")}Categories and products</h2><p class="muted">Open one for what is happening, players, '
                     f'new entrants, deals, buying drivers, trends and research.</p><div class="cards wide">{"".join(pc)}</div></section>')
    if docs:
        cards = "".join(company_card(data, d, "../") for d in docs)
        parts.append(f'<section><h2>Companies</h2><div class="cards">{cards}</div></section>')
    else:
        parts.append('<section><h2>Companies</h2><p class="muted">No company in this industry has filed for an IPO '
                     'since tracking began. Market size, competitors and unit economics appear here when one does.</p></section>')

    market = [f for f in data.facts if f["document_id"] in ids and f["subject_type"] == "market" and f["trusted"]]
    cagr = sorted([f for f in market if f["metric"] == "market_cagr" and f["period_type"] == "range"],
                  key=lambda f: -f["value"])
    seen, pts = set(), []
    for f in cagr:
        if (f["entity"], f["period"]) not in seen:
            seen.add((f["entity"], f["period"]))
            pts.append((f"{f['entity']} ({period_label(f['period'])})", f["value"],
                        f"{data.by_id[f['document_id']]['company']}, page {f['page']}"))
    if pts:
        parts.append('<section><h2>How fast the market is growing</h2>'
                     + hbar_chart(pts[:15], fmt_for("percent"), "CAGR by market and segment",
                                  "as stated in the industry reports inside these filings") + '</section>')
    rest = [f for f in market if f["metric"] != "market_cagr"]
    if rest:
        parts.append('<section><h2>Market size and shares</h2>' + facts_table(rest, data, "../", rows_by="entity", who="Market or segment") + '</section>')

    peers = [f for f in data.facts if f["document_id"] in ids and f["subject_type"] == "peer" and f["trusted"]]
    own = [f for f in data.facts if f["document_id"] in ids and f["subject_type"] == "company" and f["trusted"]
           and f["metric"] in ("revenue_from_operations", "ebitda_margin", "pat_margin", "gross_margin")
           and f["period_type"] == "fiscal_year"]
    if peers or own:
        parts.append('<section><h2>Competitors side by side</h2>'
                     '<p class="muted">The companies above plus the peers their filings benchmark against.</p>'
                     + facts_table(own + peers, data, "../", rows_by="entity", max_periods=4) + '</section>')

    cl = [c for c in data.claims if c["document_id"] in ids]
    if cl:
        parts.append(f'<section><h2>Consumer behaviour and trends</h2>{claims_html(cl, data, "../", show_company=True)}</section>')
    return page(ind["name"], "".join(parts), "../", "industries.html", updated)


def company_card(data: Data, d, root="") -> str:
    ind = data.industries.get(d["industry"] or "", {})
    h = headline(data, d)[:2]
    nums = "".join(f'<div><b>{E(v)}</b><span>{E(l)}</span></div>' for v, l, _ in h)
    desc = (d["profile"] or {}).get("sub_segment") or (d.get("summary") or "")[:140]
    return (f'<a class="card" href="{root}company/{d["slug"]}.html"><div class="ct">{E(d["company"])}</div>'
            f'<div class="cs">{E(ind.get("name", SECTOR_NAMES.get(d["sector"], "")))}</div>'
            f'<p>{E(desc)}</p><div class="cn">{nums}</div></a>')


def rel_pts(s) -> str:
    r = s.get("interest_rel")
    return "–" if r is None else f"{r:+.0f}"


def home(data: Data, updated) -> str:
    trusted = [f for f in data.facts if f["method"].startswith("llm:") and f["trusted"]]
    covered = {d["industry"] for d in data.extracted if d["industry"]}
    n_theories = len({t for p in data.papers.values() for t in p["theories"]})
    from .research import DEAL_EVENTS, YEAR_AGO, news_list
    from ..collectors.news import event_type
    n_prod = sum(1 for p in data.products.values() if p["kind"] == "product")
    n_by_ind = Counter(p["industry"] for p in data.products.values() if p["kind"] == "product")
    itiles = "".join(f'<a class="itile" href="industry/{iid}.html">{industry_icon(iid)}<span>{E(ind["name"])}'
                     f'<small>{n_by_ind[iid]} products</small></span></a>'
                     for iid, ind in data.industries.items() if n_by_ind.get(iid))
    parts = ['<div class="hero"><div class="eyebrow">Research for investors · updated daily</div>',
             '<h1>India’s consumer and fintech markets, read from the source.</h1>',
             '<p class="lede">Every product has one page: what is happening, who leads, who is new, deals, what drives '
             'buying, trends, market size, alternatives, and the research on its Indian consumers. Every line links to its source.</p>',
             '<form class="search" action="explore.html" method="get" role="search">'
             '<input name="q" type="search" placeholder="Search a product: shampoo, protein bars, UPI, sneakers…" aria-label="Search products"></form>',
             '<p><a class="cta" href="explore.html">Explore the database</a> <a class="cta ghost" href="deals.html">Latest deals</a> '
             '<a class="cta ghost" href="theories.html">Theory library</a></p></div>',
             tiles([(f"{n_prod}", f"products in {len({p['industry'] for p in data.products.values()})} industries", ""),
                    (f"{len(data.papers):,}", "research papers and theses", ""),
                    (f"{len(getattr(data, 'reps', [])) or len(data.articles):,}", "Indian news stories", ""),
                    (str(len(data.theories)), "consumer-behaviour theories", ""),
                    (str(len(data.docs)), "IPO filings tracked", ""),
                    (f"{len(trusted):,}", "verified numbers from filings", "")])]
    recent = [a for a in getattr(data, "reps", data.articles.values())        # Indian stories, de-duplicated
              if a["published"] >= YEAR_AGO and event_type(a["title"]) in DEAL_EVENTS][:10]
    for a in recent:
        a["event"] = event_type(a["title"])
    mom = getattr(data, "mom", {}) or {}
    hot = sorted((t for t, s in mom.items() if s.get("heat") is not None and data.products[t]["kind"] == "product"
                  and (s["deals"] or s["entrants"] or s["interest_rel"] is not None)), key=lambda t: -mom[t]["heat"])[:12]
    if hot:
        from .research import badge
        rows = []
        for i, t in enumerate(hot, 1):
            s_ = mom[t]
            ser = [v for _, v in (s_.get("interest_series") or [])][-24:]
            rows.append(f'<tr><td class="num">{i}</td><td><a href="product/{t}.html"><b>{E(data.products[t]["name"])}</b></a>'
                        f'<div class="pm">{E(data.industries.get(data.products[t]["industry"], {}).get("name", ""))}</div></td>'
                        f'<td class="left">{badge(s_)}</td><td class="num">{s_["deals"]}</td>'
                        f'<td class="num">{s_["entrants"]}</td><td class="num">{E(rel_pts(s_))}</td>'
                        f'<td>{sparkline(ser, 90, 22) if len(ser) >= 6 else ""}</td></tr>')
        parts.append('<section id="hot"><h2>' + icon("trend", "orange") + 'Heating up</h2><p class="muted">Products ranked by a heat score '
                     '(0-100) from deals, new brands, reader interest, research output and news momentum. '
                     '<a href="method.html">How it is scored</a></p><div class="scroll"><table class="data left"><thead><tr>'
                     '<th class="num">#</th><th>Product</th><th>Momentum</th><th class="num">Deals, 12m</th>'
                     '<th class="num">New brands</th><th class="num">Interest vs typical</th><th>Readers, 24 months</th></tr></thead>'
                     f'<tbody>{"".join(rows)}</tbody></table></div></section>')

    # the database at a glance: charts that review what is collected
    L = getattr(data, "links", None)
    charts = []
    yrs = Counter(p.get("year") for p in data.papers.values() if p.get("year"))
    pts = [(str(y), yrs[y]) for y in range(2010, NOW_YEAR + 1)]
    if sum(v for _, v in pts):
        charts.append(bar_chart(pts, lambda x, short=False: f"{x:,.0f}", "Research on Indian consumers, per year",
                                "papers and theses in the database by year published"))
    reps = [a for a in getattr(data, "reps", []) if a["published"] >= YEAR_AGO]
    this_month = datetime.now(timezone.utc).strftime("%Y-%m")
    months = sorted({a["published"][:7] for a in reps} - {this_month})[-12:]     # full months only
    if len(months) >= 3:
        lab = lambda m: datetime.strptime(m, "%Y-%m").strftime("%b %y") if (len(months) - 1 - months.index(m)) % 2 == 0 else ""
        ser = {name: [(m, sum(1 for a in reps if a["published"][:7] == m and a["event"] in evs)) for m in months]
               for name, evs in (("Funding", {"funding"}), ("Acquisitions and IPOs", {"acquisition", "ipo"}), ("Launches", {"launch"}))}
        charts.append(line_chart(ser, lambda x, short=False: f"{x:,.0f}", "Deals and launches per month",
                                 "Indian news stories, one per story; history grows daily", xlabel=lab))
    if L is not None:
        T = data.products
        deal_ind = Counter()
        for a in reps:
            if a["event"] in DEAL_EVENTS:
                deal_ind.update({T[t]["industry"] for t in a["all_topics"] if t in T})
        if deal_ind:
            charts.append(hbar_chart([(data.industries.get(i, {"name": i})["name"], n, "") for i, n in deal_ind.most_common(10)],
                                     lambda x, short=False: f"{x:,.0f}", "Where the deals are",
                                     "funding, M&A and IPO stories in the last 12 months, by industry"))
        res_ind = Counter()
        for pid, ts in L.paper_topics.items():
            res_ind.update({T[t]["industry"] for t in ts})
        if res_ind:
            charts.append(hbar_chart([(data.industries.get(i, {"name": i})["name"], n, "") for i, n in res_ind.most_common(10)],
                                     lambda x, short=False: f"{x:,.0f}", "Where the research is",
                                     "papers on Indian consumers, by industry"))
    if charts:
        parts.append(f'<section id="coverage"><h2>{icon("layers", "teal")}The database at a glance</h2>'
                     f'<p class="muted">What has been collected so far. Hover a bar for its number; each chart has a table view.</p>'
                     f'<div class="charts">{"".join(charts)}</div></section>')
    if recent:
        parts.append(f'<section id="deals"><h2>{icon("coins", "green")}Latest deals</h2>{news_list(recent, data)}'
                     f'<p><a class="more-link" href="deals.html">All deals and launches</a></p></section>')
    parts.append(f'<section id="industries"><h2>{icon("grid", "gray")}Browse by industry</h2><div class="itiles">{itiles}</div></section>')
    cards = "".join(company_card(data, d) for d in data.extracted)
    parts.append(f'<section><h2>{icon("building", "blue")}Companies analysed from IPO filings</h2><div class="cards">{cards}</div></section>')

    cagr = [f for f in data.facts if f["metric"] == "market_cagr" and f["period_type"] == "range" and f["trusted"]
            and f["entity"].lower().startswith(("india", "indian")) and period_key(f["period"]) >= 2027]
    cagr.sort(key=lambda f: -f["value"])
    seen, pts = set(), []
    for f in cagr:
        if (f["entity"], f["period"]) not in seen:
            seen.add((f["entity"], f["period"]))
            pts.append((f"{f['entity']} ({period_label(f['period'])})", f["value"],
                        f"{data.by_id[f['document_id']]['company']} filing, page {f['page']}"))
    if pts:
        parts.append(f'<section><h2>{icon("trend", "orange")}Fastest-growing Indian markets (forecasts)</h2>'
                     + hbar_chart(pts[:10], fmt_for("percent"), "Forecast CAGR",
                                  "from the industry reports inside IPO filings") + '</section>')

    upi_v = sorted([(f["period"], f["value"]) for f in data.upi if f["metric"] == "transaction_value"], key=lambda t: period_key(t[0]))
    upi_n = sorted([(f["period"], f["value"]) for f in data.upi if f["metric"] == "transaction_volume"], key=lambda t: period_key(t[0]))
    if upi_v:
        parts.append(f'<section><h2>{icon("card", "indigo")}UPI</h2><div class="grid2">'
                     + bar_chart([(period_label(p), v) for p, v in upi_n], fmt_for("million transactions"),
                                 "UPI transactions per year", "count, source: MeitY via data.gov.in")
                     + bar_chart([(period_label(p), v) for p, v in upi_v], fmt_for("INR crore"),
                                 "UPI value per year", "₹, source: MeitY via data.gov.in")
                     + '</div></section>')

    rows = "".join(f'<tr><td>{E(d["published_date"] or "")}</td><td>{company_link(d)}</td><td>{E(d["doc_type"] or "")}</td>'
                   f'<td>{E(SECTOR_NAMES.get(d["sector"], d["sector_hint"] or "not yet read"))}</td></tr>'
                   for d in data.docs[:10])
    parts.append(f'<section><h2>{icon("doc", "purple")}Latest IPO filings</h2><div class="scroll"><table class="data plain"><thead><tr><th>Filed</th><th>Company</th>'
                 f'<th>Type</th><th>Sector</th></tr></thead><tbody>{rows}</tbody></table></div>'
                 f'<p><a class="more-link" href="pipeline.html">All filings</a></p></section>')
    return page("Overview", "".join(parts), "", "index.html", updated)


def company_link(d, root="") -> str:
    if d["status"] == "extracted":
        return f'<a href="{root}company/{d["slug"]}.html">{E(d["company"])}</a>'
    return E(d["company"] or "")


def companies_page(data: Data, updated) -> str:
    groups = defaultdict(list)
    for d in data.extracted:
        groups[data.industries.get(d["industry"] or "", {}).get("name", "Unclassified")].append(d)
    body = ['<h1>Companies</h1><p class="lede">Companies whose IPO filings have been read in full: '
            'fintech, D2C and consumer brands.</p>']
    for name in sorted(groups):
        body.append(f'<h2>{E(name)}</h2><div class="cards">{"".join(company_card(data, d) for d in groups[name])}</div>')
    return page("Companies", "".join(body), "", "companies.html", updated)


def industry_ids(data: Data, by_ind) -> list[str]:
    """Industries that get a page: those with products, plus any with analysed filings."""
    with_products = {p["industry"] for p in data.products.values()}
    return [i for i in data.industries if i in with_products or i in by_ind]


def industries_page(data: Data, by_ind, updated) -> str:
    groups = defaultdict(list)
    for iid in industry_ids(data, by_ind):
        ind = data.industries[iid]
        docs = by_ind.get(iid, [])
        prods = [p for p in data.products.values() if p["industry"] == iid and p["kind"] == "category"]
        n_papers = len({x for pid, p in data.products.items() if p["industry"] == iid
                        for x in data.paper_links.get(pid, [])})
        n_claims = sum(1 for c in data.claims if c["document_id"] in {d["id"] for d in docs})
        groups[SECTOR_NAMES.get(ind["sector"], "Other")].append(
            f'<a class="card" href="industry/{iid}.html">{industry_icon(iid)}<div class="ct">{E(ind["name"])}</div>'
            f'<p>{E(", ".join(p["name"] for p in prods))}</p>'
            f'<div class="cn"><div><b>{n_papers}</b><span>papers</span></div>'
            f'<div><b>{len(docs)}</b><span>companies</span></div><div><b>{n_claims}</b><span>filing insights</span></div></div></a>')
    body = "".join(f'<h2 class="group">{E(g)}</h2><div class="cards">{"".join(c)}</div>' for g, c in groups.items())
    return page("Industries", f'<div class="page-head">{icon("grid", "indigo", "xl")}<h1>Industries</h1></div><p class="lede">One page per industry: its products, the research '
                'on its consumers, and (where companies have filed for an IPO) market size, competitors and unit economics.</p>'
                + body, "", "industries.html", updated)


def insights_page(data: Data, updated) -> str:
    kinds = [k for k in KIND_ORDER if any(c["kind"] == k for c in data.claims)]
    chips = '<button class="chip on" data-k="">All</button>' + "".join(
        f'<button class="chip" data-k="{k}">{E(KIND_NAMES[k])}</button>' for k in kinds)
    items = []
    for c in data.claims:
        d = data.by_id.get(c["document_id"])
        ind = data.industries.get(c["industry"] or "", {}).get("name", "")
        items.append(f'<li data-k="{E(c["kind"])}"><span class="tag">{E(KIND_NAMES.get(c["kind"], c["kind"]))}</span>'
                     f'<span class="subj">{E(c["subject"])}</span> {E(c["statement"])}'
                     f'<details><summary>{E(ind)} · {company_link(d) if d else ""} · '
                     f'{src_link(d, c["page"], "", "page " + str(c["page"]))}</summary>'
                     f'<blockquote>“{E(c["quote"])}”</blockquote></details></li>')
    return page("Consumer insights",
                '<h1>Consumer insights</h1><p class="lede">How Indians buy, pay and choose, from the research reports '
                'inside IPO filings. Each point keeps the exact sentence it came from.</p>'
                f'<div class="filters"><input id="q" type="search" placeholder="Search, e.g. Tier 2, UPI, premium">'
                f'<div class="chips">{chips}</div></div><ul class="claims" id="list">{"".join(items)}</ul>'
                '<p id="count" class="muted"></p>', "", "insights.html", updated)


def pipeline_page(data: Data, updated) -> str:
    sectors = sorted({d["sector"] for d in data.docs if d["sector"]}, key=lambda s: list(SECTOR_NAMES).index(s) if s in SECTOR_NAMES else 99)
    chips = '<button class="chip on" data-k="">All</button>' + "".join(
        f'<button class="chip" data-k="{s}">{E(SECTOR_NAMES.get(s, s))}</button>' for s in sectors)
    status = {"extracted": "Analysed", "skipped": "Outside focus", "discovered": "Waiting", "downloaded": "Waiting",
              "failed": "Could not read"}
    rows = "".join(f'<tr data-k="{E(d["sector"] or "")}"><td>{E(d["published_date"] or "")}</td><td>{company_link(d)}</td>'
                   f'<td>{E(d["doc_type"] or "")}</td><td>{E(SECTOR_NAMES.get(d["sector"], "not yet read"))}</td>'
                   f'<td>{E(status.get(d["status"], d["status"]))}</td>'
                   f'<td>{src_link(d, 1, "", "PDF") if d.get("file_url") else ""}</td></tr>' for d in data.docs)
    return page("IPO pipeline", '<h1>IPO pipeline</h1><p class="lede">Every draft offer document filed with SEBI, '
                'sorted by sector. Fintech, D2C and consumer-brand filings are read in full.</p>'
                f'<div class="filters"><div class="chips">{chips}</div></div>'
                '<div class="scroll"><table class="data" id="list"><thead><tr><th>Filed</th><th>Company</th><th>Type</th>'
                f'<th>Sector</th><th>Status</th><th>Filing</th></tr></thead><tbody>{rows}</tbody></table></div>',
                "", "pipeline.html", updated)


def health_table() -> str:
    from ..health import report
    try:
        r = report()
    except Exception as e:          # the site must still build
        return f"<p>Health check failed to run: {E(str(e))}</p>"
    rows = "".join(f'<tr><td class="{"ok" if c["ok"] else "gap"}">{"OK" if c["ok"] else "Check"}</td>'
                   f'<td>{E(c["check"])}</td><td>{E(c["detail"])}</td></tr>' for c in r["checks"])
    return (f'<p>Checked {E(r["at"][:16].replace("T", " "))} UTC, after the daily collection.</p>'
            f'<table class="plain"><thead><tr><th></th><th>Check</th><th>Result</th></tr></thead><tbody>{rows}</tbody></table>')


def method_page(updated) -> str:
    return page("Method", """<h1>How this works</h1>
<p class="lede">A free research engine. It reads public documents every day and keeps only what it can check.</p>
<section><h2>1. Collect</h2><p>Every morning it reads SEBI's list of draft IPO documents, plus government data
(UPI statistics from MeitY via data.gov.in). Sites that refuse automated access are never bypassed.</p></section>
<section><h2>2. Read</h2><p>A free AI model running on GitHub's servers reads each filing. It first decides the sector
(who pays the company?). Fintech, D2C and consumer-brand filings are then read in full: the key-metrics pages, the
"Our Business" overview, and the industry report inside the filing (market size and growth, consumer behaviour,
competitor benchmarks).</p></section>
<section><h2>Research papers</h2><p>For each of the products listed under Explore, the database searches
OpenAlex (a free, open index of over 250 million scholarly works) for studies of that product's consumers in India.
A paper is kept only if the product is named in its title (or twice in its abstract), India is named, and it is about
consumers, customers or adoption. Key findings are sentences copied unchanged from the abstract; nothing is
rewritten by AI. A paper is tagged with a theory when its abstract names the theory or its core concepts. Searches are
refreshed monthly, so new papers appear on their own. Without an OpenAlex API key the free daily budget covers about
30 products a day, so the first pass over every product takes a couple of weeks.</p>
<p><b>Through the theories.</b> A second search looks for Indian consumer studies by the theory they apply (125 theories,
from the Technology Acceptance Model to impulse buying and financial literacy), which finds research that names no
single product. A paper is kept only if its abstract names the theory, India and the people studied. Such a paper also
appears on a product page when it passes that product's rule above. Each theory's founding paper is looked up once
in OpenAlex and linked only when the title and year match closely; "proposed by" is the attribution as commonly cited.</p></section>
<section><h2>News, players and new entrants</h2><p>Every day, for every product, it searches Google News (India
edition) twice: once with business words (funding, launch, acquisition, revenue) and once with consumer words (trend,
demand, survey). Only the headline, source, date and link are kept, and only when the headline names the product.
Each headline gets a type (funding, acquisition, IPO, launch, results, regulation, marketing, market, buyer guide)
from fixed word rules. A free AI model on GitHub reads business headlines and lists the companies and brands in them;
a name is kept only if it is printed in the headline and the model calls it a company or brand (people, places,
regulators are left out). Before anything is counted the news is cleaned by fixed rules: the same story from several
outlets within 3 days is one line (the others are linked as "also"); headlines with no sign of India (no Indian place,
rupee figure, regulator or Indian outlet) are listed apart as global or unclear and not counted; market-research press
releases appear only under Market size; and headlines about another product that shares a word (pet shampoo, car
perfume) are dropped from the product. <b>Leading players</b> are ranked by how many business headlines
named them in the last 12 months: this is share of attention in the news, <b>not market share</b>. <b>New
entrants</b> are brands the headline describes as new (a launch, a debut, a first funding round).
<b>What drives buying</b> counts how many research papers' findings mention each driver (price, ingredients, trust,
reviews and so on), with the sentences as evidence. Google returns about 100 headlines per search, so the history
gets deeper every day the collector runs.</p></section>
<section><h2>Is it running?</h2>""" + health_table() + """</section>
<section><h2>3. Check</h2><ul>
<li><b>Numbers</b> must be printed on the page they came from, or they are thrown out.</li>
<li><b>Labels and units</b> must fit: a margin must be a percentage, a count is not money. If not, the number is kept under the label the filing prints.</li>
<li><b>Quotes</b> behind every consumer insight must be found on the page, word for word.</li>
<li><b>Competitor names</b> must appear in the filing.</li>
<li>Numbers whose unit or period stays unclear are shown only under “Needs review”.</li></ul></section>
<section><h2>Limits</h2><p>Detailed numbers exist only for companies that file with SEBI. Market figures come from research
reports the companies commissioned; they are shown as stated, with their source page, not as independent estimates.
The AI can still misread a table; that is why every number links to its page.</p></section>""",
                "", "method.html", updated)


# ----------------------------------------------------------------- build

def build(db_path: Path = DB_PATH, out: Path = OUT) -> dict:
    data = Data(db_path)
    updated = datetime.now(timezone.utc).strftime("%d %b %Y")
    if out.exists():
        shutil.rmtree(out)
    (out / "company").mkdir(parents=True)
    (out / "industry").mkdir()
    shutil.copytree(ASSETS, out / "assets")
    write = lambda rel, s: (out / rel).write_text(s, encoding="utf-8")

    by_ind = defaultdict(list)
    for d in data.extracted:
        by_ind[d["industry"] or "other"].append(d)
        write(f"company/{d['slug']}.html", company_page(data, d, updated))
    import sys
    from . import research
    research_stats = research.write_all(sys.modules[__name__], data, out, updated)   # also writes companies.html
    for iid in industry_ids(data, by_ind):
        write(f"industry/{iid}.html", industry_page(data, iid, data.industries.get(iid, {"name": "Other", "sector": "other"}),
                                                    by_ind.get(iid, []), updated))
    write("index.html", home(data, updated))
    from . import workbench
    print(workbench.write_all(sys.modules[__name__], data, out, updated))
    from .about import about_page
    write("about.html", about_page(sys.modules[__name__], data, updated))
    write("industries.html", industries_page(data, by_ind, updated))
    write("insights.html", insights_page(data, updated))
    write("pipeline.html", pipeline_page(data, updated))
    write("method.html", method_page(updated))
    (out / ".nojekyll").write_text("")
    return {"companies": len(data.extracted), "industries": len(industry_ids(data, by_ind)), "claims": len(data.claims),
            "products": research_stats["products"], "papers": research_stats["papers"],
            "pages": len(list(out.rglob("*.html")))}


if __name__ == "__main__":
    print(build())
