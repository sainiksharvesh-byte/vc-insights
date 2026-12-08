"""The research database part of the website.

- Explore: search any product, or pick industry → category → product.
- One dossier page per topic (category or product), answering what an investor checks:
  what is happening, who leads, who is new, deals, what drives buying, trends, market size,
  alternatives, research, filings, regulation, and a checklist of what is known.
- Theory library and a deals feed.

Sources, all linked: research papers (OpenAlex), news headlines (Google News), names in
headlines (local model, verified against the headline), IPO filings (SEBI).
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from .. import filestore
from ..collectors.news import BUSINESS_EVENTS, EVENT_NAMES, event_type
from ..collectors.papers import relevant as paper_relevant
from ..drivers import drivers_for
from ..extract.news_names import GENERIC, KEEP_KINDS, _norm
from ..newsclean import is_india, is_report, stories, wrong_topic
from ..products import mentions, products_in
from .icons import SECTION, icon, industry_icon

E = html.escape
SECTOR_GROUPS = [("Fintech", {"fintech"}), ("D2C and consumer brands", {"d2c", "consumer_brand"}),
                 ("Consumer services", {"consumer_services"})]
NOW = datetime.now(timezone.utc)
YEAR_AGO = (NOW - timedelta(days=365)).isoformat()
QUARTER_AGO = (NOW - timedelta(days=92)).isoformat()
DEAL_EVENTS = {"funding", "acquisition", "ipo"}


def norm_name(s: str) -> str:
    """Comparable form of a company name; "Kwality Wall's" and "Kwality Walls" give the same."""
    return re.sub(r"[^a-z0-9&]+", " ", s.lower().replace("’", "").replace("'", "")).strip()


# ----------------------------------------------------------------- linking

class Links:
    """Everything linked to each topic (category or product)."""

    def __init__(self, data):
        self.data = data
        T = data.products
        self.cats = {t: v for t, v in T.items() if v["kind"] == "category"}
        self.by_industry = defaultdict(list)            # industry -> [category ids]
        for cid, c in self.cats.items():
            self.by_industry[c["industry"]].append(cid)

        # papers: a category also shows its products' papers
        tf = data.topic_files
        own = {t: [i for i in (tf.get(t) or {}).get("papers", []) if i in data.papers] for t in T}
        # papers found through a theory join a product when they pass that product's relevance rule
        linked = {i for ids in own.values() for i in ids}
        self.theory_found = {th: [i for i in f.get("papers", []) if i in data.papers]
                             for th, f in getattr(data, "theory_files", {}).items()}
        # every paper in the database (found for any product or theory) joins each other product it is
        # about, when it passes that product's relevance rule: a paper on snacks and ice cream counts for both
        owned = {t: set(ids) for t, ids in own.items()}
        for i, p in data.papers.items():
            text = p["title"] + " " + (p.get("abstract") or "")
            for t in products_in(text):
                if T[t]["kind"] == "product" and i not in owned[t] and paper_relevant(p["title"], p.get("abstract") or "", t):
                    own[t].append(i)
                    owned[t].add(i)
        # how each study was done (method, sample, place, population), read by fixed rules
        from ..evidence import profile
        for p in data.papers.values():
            p["_ev"] = profile(p)
        self.papers = {}
        for t, v in T.items():
            ids = list(own[t])
            if v["kind"] == "category":
                seen = set(ids)
                for p in v["products"]:
                    ids += [i for i in own[p] if i not in seen]
                    seen.update(own[p])
            self.papers[t] = [data.papers[i] for i in ids]
        self.paper_topics = defaultdict(list)
        for t in T:
            for i in own[t]:
                self.paper_topics[i].append(t)

        # news, cleaned (pipeline/newsclean.py): one entry per story, Indian news apart from global/unclear
        # headlines and from market-report press releases, headlines about another product dropped
        self.articles, self.global_news, self.reports = defaultdict(list), defaultdict(list), defaultdict(list)
        for a in data.articles.values():
            a["event"] = event_type(a["title"])              # current rules
        groups = stories(list(data.articles.values()))
        self.reps = []                                       # Indian news stories, all topics
        for rid, ids in groups.items():
            copies = [data.articles[i] for i in ids]
            a = copies[0]
            a["also"] = copies[1:]
            a["india"] = any(is_india(c) for c in copies)
            a["report"] = is_report(a)
            a["all_topics"] = sorted({t for c in copies for t in c["topics"]})
            target = self.reports if a["report"] else self.articles if a["india"] else self.global_news
            if not a["report"] and a["india"]:
                self.reps.append(a)
            for t in a["all_topics"]:
                if t not in T or wrong_topic(a["title"], T[t]):
                    continue
                target[t].append(a)
                cat = T[t]["category"]
                if T[t]["kind"] == "product" and a not in target[cat]:
                    target[cat].append(a)
        for lists in (self.articles, self.global_news, self.reports):
            for t in lists:
                lists[t].sort(key=lambda a: a["published"], reverse=True)
        self.reps.sort(key=lambda a: a["published"], reverse=True)

        # filings: statements and market numbers that name the topic; companies in the industry
        self.claims, self.claims_wide = defaultdict(list), defaultdict(list)
        for c in data.claims:
            hits = products_in(" ".join([c["subject"], c["statement"], c["quote"]]), c["industry"])
            for t in hits:
                self.claims[t].append(c)
            if not hits and c["industry"]:
                self.claims_wide[c["industry"]].append(c)
        self.market, self.market_wide = defaultdict(list), defaultdict(list)
        for f in data.facts:
            if f["subject_type"] != "market" or not f["trusted"] or not f["method"].startswith("llm:"):
                continue
            d = data.by_id.get(f["document_id"])
            ind = d["industry"] if d else None
            hits = products_in(f"{f['entity']} {f['label'] or ''}", ind)
            for t in hits:
                self.market[t].append(f)
            if not hits and ind:
                self.market_wide[ind].append(f)
        self.market["upi"] += data.upi
        self.companies = defaultdict(list)
        for d in data.extracted:
            for t, v in T.items():
                if v["industry"] == d["industry"]:
                    self.companies[t].append(d)

        self.theory_papers = defaultdict(list)          # every stored paper that names the theory
        for p in data.papers.values():
            for th in p["theories"]:
                self.theory_papers[th].append(p)

    # -------------------------------------------------- players, entrants, deals

    def named(self, t):
        """[(article, names)] for business headlines of a topic in the last 12 months."""
        out = []
        for a in self.articles.get(t, []):
            if a["published"] < YEAR_AGO or a["event"] not in BUSINESS_EVENTS | {"marketing"}:
                continue
            rec = self.data.names.get(a["id"])
            # the product itself ("UPI" on the UPI page) is not a player in its own category
            # older name records (before version 2) may hold regulators or people; drop what is known
            names = [n for n in rec["names"] if not mentions(n["name"], t) and n.get("kind", "company") in KEEP_KINDS
                     and _norm(n["name"]) not in GENERIC] if rec else None
            out.append((a, names))
        return out

    def players(self, t, limit=15):
        """Companies/brands ranked by business headlines naming them (12 months)."""
        count, display, parent, latest = Counter(), {}, {}, {}
        named = self.named(t)
        keys = {norm_name(n["name"]) for _, ns in named for n in ns or []}

        def root(k):          # "parachute advansed protein shampoo" -> "parachute advansed" when both are named
            shorter = [s for s in keys if s != k and k.startswith(s + " ")]
            return min(shorter, key=len) if shorter else k

        for a, names in named:
            seen = set()
            for n in names or []:
                k = root(norm_name(n["name"]))
                display.setdefault(k, Counter())[n["name"]] += norm_name(n["name"]) == k
                if k in seen:
                    continue
                seen.add(k)
                count[k] += 1
                if n["parent"]:
                    parent[k] = n["parent"]
                latest.setdefault(k, a)
        for k in display:
            if not +display[k]:
                display[k] = Counter({k: 1})
        return [{"name": display[k].most_common(1)[0][0], "parent": parent.get(k, ""), "n": c, "latest": latest[k]}
                for k, c in count.most_common(limit)]

    def entrants(self, t):
        """Brands the news calls new (launched, startup, early round) in the last 12 months."""
        out, seen = [], set()
        for a, names in sorted(self.named(t), key=lambda x: x[0]["published"]):
            for n in names or []:
                k = norm_name(n["name"])
                if n["new"] and n["role"] == "subject" and k not in seen:
                    seen.add(k)
                    out.append({"name": n["name"], "parent": n["parent"], "article": a})
        return list(reversed(out))

    def deals(self, t, since=YEAR_AGO):
        return [a for a in self.articles.get(t, []) if a["event"] in DEAL_EVENTS and a["published"] >= since]

    def untested_theories(self, t) -> list[tuple[str, int]]:
        """Theories found in papers on sibling products of the same category but in none on this product."""
        T = self.data.products
        if T[t]["kind"] != "product":
            return []
        mine = self.theories_for(t)
        cat = T[t]["category"]
        other = Counter()
        for s in T[cat]["products"]:
            if s != t:
                other.update(self.theories_for(s))
        return [(th, n) for th, n in other.most_common() if th not in mine and n >= 2 and th in self.data.theories]

    def theories_for(self, t) -> Counter:
        return Counter(th for p in self.papers[t] for th in p["theories"])


# ----------------------------------------------------------------- small pieces

def paper_url(p) -> str:
    return p["doi"] or f"https://openalex.org/{p['id']}"


def authors_short(p) -> str:
    a = p["authors"]
    if not a:
        return ""
    return a[0] + (" et al." if len(a) > 2 else f" and {a[1]}" if len(a) == 2 else "")


def cited(p) -> str:
    return f" · cited {p['cited_by']:,}×" if p["cited_by"] else ""


TYPE_NAMES = {"article": "Article", "review": "Review", "book-chapter": "Book chapter", "preprint": "Preprint",
              "dissertation": "Thesis"}


def paper_item(p, theories, root="../") -> str:
    tags = "".join(f'<a class="tag" href="{root}theory/{t}.html">{E(theories[t]["name"])}</a>'
                   for t in p["theories"] if t in theories)
    kind = TYPE_NAMES.get(p.get("type") or "", "")
    meta = " · ".join(x for x in [kind, authors_short(p), str(p["year"] or ""), p["venue"] or ""] if x) + cited(p)
    finds = "".join(f"<blockquote>“{E(s)}”</blockquote>" for s in p["findings"])
    free = (f' · <a href="{E(p["oa_url"])}" target="_blank" rel="noopener">free full text</a>' if p["oa_url"] else "")
    return (f'<li class="paper" data-k="{E(p.get("type") or "article")}">'
            f'<a class="pt" href="{E(paper_url(p))}" target="_blank" rel="noopener">{E(p["title"])}</a>'
            f'<div class="pm">{E(meta)}</div>'
            + (f'<div class="pf"><span class="muted">Key findings, in the paper\'s words:</span>{finds}</div>' if finds else "")
            + (f'<div class="ptags">{tags}</div>' if tags else "")
            + f'<details><summary>Abstract{free}</summary><p>{E(p["abstract"] or "")}</p></details></li>')


def paren(parent: str) -> str:
    return f' <span class="muted">({E(parent)})</span>' if parent else ""


def date_short(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%d %b %y")
    except ValueError:
        return iso[:10]


def news_item(a, data=None) -> str:
    names = ""
    if data is not None:
        rec = data.names.get(a["id"])
        if rec and rec["names"]:
            names = " · " + ", ".join(E(n["name"]) for n in rec["names"] if n["role"] == "subject")
    return (f'<li data-k="{E(a["event"])}"><span class="tag ev-{E(a["event"])}">{E(EVENT_NAMES.get(a["event"], a["event"]))}</span>'
            f'<a href="{E(a["link"])}" target="_blank" rel="noopener">{E(a["title"])}</a>'
            f'<div class="pm">{E(date_short(a["published"]))} · {E(a["source"])}{names}{also_html(a)}</div></li>')


def also_html(a) -> str:
    """'also in Mint, ET +2', each a link, when other outlets ran the same story."""
    also = a.get("also") or []
    if not also:
        return ""
    shown = "".join(f'<a class="also" href="{E(c["link"])}" target="_blank" rel="noopener">{E(c["source"])}</a>'
                    for c in also[:3])
    more = f' +{len(also) - 3}' if len(also) > 3 else ""
    return f' · <span class="alsos">also {shown}{more}</span>'


def news_list(items, data, lid="", chips=False) -> str:
    if not items:
        return '<p class="muted">No headlines yet.</p>'
    chip = ""
    if chips:
        kinds = [k for k in EVENT_NAMES if any(a["event"] == k for a in items)]
        chip = ('<div class="chips" data-for="' + lid + '"><button class="chip on" data-k="">All</button>'
                + "".join(f'<button class="chip" data-k="{k}">{E(EVENT_NAMES[k])}</button>' for k in kinds) + '</div>')
    return chip + f'<ul class="news"{f" id={lid}" if lid else ""}>{"".join(news_item(a, data) for a in items)}</ul>'


def section(sid, title, body, note="") -> str:
    ic = icon(*SECTION[sid]) if sid in SECTION else ""
    return (f'<section id="{sid}"><h2>{ic}{E(title)}</h2>' + (f'<p class="muted">{note}</p>' if note else "") + body + '</section>')


# ----------------------------------------------------------------- summary and momentum

ARROW = {"Rising": "▲", "Cooling": "▼", "Steady": "●", "Early data": "○"}


def badge(s) -> str:
    word, colour = s["label"]
    heat = f'<span class="heat" title="Rank among all products on interest, research, deals, entrants and news (0-100)">Heat {s["heat"]}</span>' \
        if s.get("heat") is not None else ""
    return f'<div class="badges"><span class="badge" style="--t:var(--c-{colour})">{ARROW[word]} {E(word)}</span>{heat}</div>'


def _sig(value, label, sub="", tone="", extra="") -> str:
    cls = {"up": "up", "down": "down"}.get(tone, "")
    return (f'<div class="sig"><div class="sl">{E(label)}</div><div class="sv {cls}">{value}</div>'
            f'{f"<div class=ss>{sub}</div>" if sub else ""}{extra}</div>')


def signals_html(s, b) -> str:
    out = []
    if s["interest_rel"] is not None:
        r = s["interest_rel"]
        spark = b.sparkline([v for _, v in s["interest_series"][-36:]])
        out.append(_sig(f'{"▲" if r >= 0 else "▼"} {r:+.0f} pts', "Reader interest vs typical product",
                        f'{s["interest"]:+.0f}% a year (typical {s["interest_median"]:+.0f}%) · Wikipedia', "up" if r >= 0 else "down", spark))
    else:
        out.append(_sig("–", "Reader interest", "no Wikipedia article matched, or too few readers"
                        if s.get("interest_checked") else "being collected; appears within a few days"))
    if s["research"] is not None:
        out.append(_sig(f'{"▲" if s["research"] >= 0 else "▼"} {s["research"]:+.0f}%', "Research output",
                        "papers, last 3 years vs the 3 before", "up" if s["research"] >= 0 else "down"))
    else:
        out.append(_sig("–", "Research output", "too few papers to compare"))
    out.append(_sig(str(s["deals"]), "Funding, M&A, IPOs", "headlines, last 12 months"))
    out.append(_sig(str(s["entrants"]), "New entrants", "brands named as new, 12 months"))
    if s["news_ok"]:
        ch = s["news_90"] - s["news_prev_90"]
        out.append(_sig(str(s["news_90"]), "Business news, 90 days", f'{ch:+d} vs the 90 days before'))
    else:
        out.append(_sig(str(s["news_90"]), "Business news, 90 days", "trend shown after 6 months of tracking"))
    return f'<div class="signals">{"".join(out)}</div>'


def summary_html(t, data) -> str:
    rec = data.summaries.get(t) or {}
    if not rec.get("sentences"):
        return ('<p class="muted">A written briefing appears here after the next daily AI run on GitHub. '
                'Until then, the signals below and the sections that follow hold every fact.</p>')
    facts = {f["n"]: f for f in rec["facts"]}

    def cite(n):
        f = facts.get(n)
        if not f:
            return ""
        ext = not f["link"].startswith("#")
        attrs = ' target="_blank" rel="noopener"' if ext else ""
        return f'<a class="cite" href="{E(f["link"] or "#")}"{attrs} title="{E(f["text"])}">{n}</a>'

    text = " ".join(f'{E(s["text"])}<span class="cites">{"".join(cite(n) for n in s["facts"])}</span>' for s in rec["sentences"])
    flist = "".join(f'<li><b>{f["n"]}.</b> {E(f["text"])}</li>' for f in rec["facts"])
    return (f'<p class="story">{text}</p>'
            f'<details class="more"><summary>How this was written</summary><p class="muted small">A free AI model wrote these '
            f'sentences on {E(date_short(rec["at"]))} from the numbered facts below, nothing else. Every name and number in a '
            f'sentence was checked against the facts it cites; {rec.get("dropped", 0)} sentence(s) failed and were removed. '
            f'Click a number to open its source.</p><ol class="facts">{flist}</ol></details>')


# ----------------------------------------------------------------- topic dossier

def watch_button(key: str, name: str, href: str) -> str:
    """Star button that saves an item to the reader's watchlist (kept in their browser only)."""
    return (f'<button class="watch" type="button" data-watch="{E(key)}" data-name="{E(name)}" data-href="{E(href)}" '
            f'aria-pressed="false" title="Add to your watchlist (saved in this browser)">☆ Watch</button>')


def _bar_rows(counter, names, total, limit=8) -> str:
    rows = ""
    for k, n in counter.most_common(limit):
        pct = round(100 * n / max(total, 1))
        rows += (f'<tr><td>{E(names.get(k, k))}</td><td class="num">{n:,}</td>'
                 f'<td class="barcell"><span class="minibar" style="width:{pct}%"></span><small>{pct}%</small></td></tr>')
    return rows


def evidence_html(t, papers, L, data) -> str:
    from ..evidence import GROUP_NAMES, METHOD_NAMES, REGION, gaps, summarise
    ev = summarise(papers)
    if not papers:
        return (f'<ul class="insights">{"".join(f"<li>{E(g)}</li>" for g in gaps(ev))}</ul>'
                '<p class="muted">Research gaps across all products: <a href="../gaps.html">Research gaps and thesis ideas</a>.</p>')
    tiles = [(f"{ev['papers']:,}", "studies", ""),
             (f"{ev['quant']:,}", "quantitative (survey, SEM, regression)", ""),
             (f"{ev['causal']:,}", "experiments or choice studies", ""),
             (f"{ev['median_n']:,}" if ev["median_n"] else "–", "typical sample (median)", ""),
             (f"{ev['total_n']:,}" if ev["total_n"] else "–", "people surveyed in all", "")]
    tbl = lambda title, rows: (f'<div><h3>{title}</h3><table class="data plain ev"><tbody>{rows}</tbody></table></div>' if rows else "")
    regions = {r: r for r in REGION}
    body = ('<div class="tiles">' + "".join(f'<div class="tile"><div class="tv">{v}</div><div class="tl">{E(l)}</div></div>'
                                           for v, l, _ in tiles) + '</div>')
    body += ('<div class="grid2">' + tbl("Methods", _bar_rows(ev["methods"], METHOD_NAMES, ev["papers"]))
             + tbl("Who was studied", _bar_rows(ev["groups"], GROUP_NAMES, ev["papers"]))
             + tbl("Where in India (region)", _bar_rows(ev["regions"], regions, ev["papers"]))
             + tbl("Where in India (state)", _bar_rows(ev["states"], {}, ev["papers"], 10)) + '</div>')
    g = gaps(ev)
    if g:
        body += '<h3>Not covered yet</h3><ul class="insights">' + "".join(f"<li>{E(x)}</li>" for x in g) + '</ul>'
    untested = L.untested_theories(t) if hasattr(L, "untested_theories") else []
    if untested:
        body += ('<p class="small">Theories used in other studies of this category but not yet tested on this product: '
                 + ", ".join(f'<a href="../theory/{E(th)}.html">{E(data.theories[th]["name"])}</a> ({n})' for th, n in untested[:6])
                 + '.</p>')
    body += (f'<p class="small"><b>Cite these studies:</b> <a href="{E(t)}.bib" download>BibTeX</a> · '
             f'<a href="{E(t)}.ris" download>RIS (Zotero, Mendeley, EndNote)</a> · '
             f'<a href="../gaps.html">Research gaps across all products</a></p>')
    return body


def topic_page(b, data, L: Links, t, updated) -> str:
    T = data.products
    v = T[t]
    ind = data.industries.get(v["industry"], {"name": v["industry"]})
    cat = T[v["category"]]
    papers, arts = L.papers[t], L.articles.get(t, [])
    year_arts = [a for a in arts if a["published"] >= YEAR_AGO]
    business = [a for a in year_arts if a["event"] in BUSINESS_EVENTS]
    players, entrants, deals = L.players(t), L.entrants(t), L.deals(t)
    named_done = sum(1 for _, n in L.named(t) if n is not None)
    named_all = len(L.named(t))
    drivers = drivers_for(papers)
    theories = L.theories_for(t)
    claims, wide = L.claims[t], L.claims_wide[v["industry"]]
    market, mwide = L.market[t], L.market_wide[v["industry"]]
    comps = L.companies[t]
    regs = [a for a in arts if a["event"] == "regulation"]
    is_cat = v["kind"] == "category"

    crumb = (f'<p class="crumb"><a href="../explore.html">Explore</a> / <a href="../industry/{E(v["industry"])}.html">{E(ind["name"])}</a>'
             + ("" if is_cat else f' / <a href="{E(cat_id(v))}.html">{E(cat["name"])}</a>') + '</p>')
    alts = "".join(f'<a class="tag" href="{a}.html">{E(T[a]["name"])}</a>' for a in v.get("alt", []) if a in T)
    siblings = [p for p in cat["products"] if p != t] if not is_cat else v["products"]
    toc = [("now", "What's happening"), ("players", "Leading players"), ("companies", "All companies"), ("entrants", "New entrants and deals"),
           ("buying", "What drives buying"), ("trends", "Trends"), ("market", "Market size"),
           ("alternatives", "Alternatives"), ("evidence", "How it's been studied"), ("research", "Research"),
           ("filings", "From IPO filings"),
           ("regulation", "Regulation"), ("checklist", "Investor checklist")]
    s = L.mom[t]
    toc.insert(0, ("summary", "The story"))
    parts = [crumb, f'<div class="page-head">{industry_icon(v["industry"], "xl")}<div><h1>{E(v["name"])}</h1>{badge(s)}</div>'
                    f'{watch_button("p:" + t, v["name"], "product/" + t + ".html")}</div>',
             f'<p class="lede">{"Category" if is_cat else "Product"} in {E(ind["name"])}. Updated daily from '
             f'research papers, news and IPO filings; every item links to its source.</p>',
             ]
    tocnav = ('<aside><p class="eyebrow">On this page</p><nav class="toc" aria-label="Sections">'
              + "".join(f'<a href="#{k}">{icon(*SECTION[k])}{E(n)}</a>' for k, n in toc) + '</nav></aside>')

    if siblings:
        label = "In this category" if is_cat else f"Also in {cat['name']}"
        parts.append(f'<div class="siblings"><span>{E(label)}</span>' + "".join(f'<a href="{s}.html">{E(T[s]["name"])}</a>' for s in siblings) + '</div>')

    # The story so far: written briefing + momentum signals
    parts.append(section("summary", "The story so far", summary_html(t, data) + signals_html(s, b),
                         f"{len(papers):,} research papers · {len(business):,} business headlines in 12 months · "
                         f"{len(theories)} consumer theories in the research."))

    # What's happening
    recent = [a for a in arts if a["published"] >= QUARTER_AGO and a["event"] != "buyer_guide"][:20]
    glob = [a for a in L.global_news.get(t, []) if a["published"] >= QUARTER_AGO and a["event"] != "buyer_guide"][:15]
    gl = (f'<details class="more"><summary>Global or unclear headlines ({len(glob)})</summary>'
          f'<p class="muted">No sign these are about India (no Indian place, rupee figure, regulator or outlet). '
          f'They are not counted in players, deals or the story.</p>{news_list(glob, data)}</details>') if glob else ""
    parts.append(section("now", "What's happening", news_list(recent, data) + gl,
                         "Indian business and consumer headlines from the last 3 months, one line per story "
                         "(other outlets that ran it are linked). Buyer guides and listicles left out."))

    # Players
    if players:
        rows = "".join(f'<tr><td><b>{E(p["name"])}</b>{paren(p["parent"])}</td>'
                       f'<td class="num">{p["n"]}</td><td><a href="{E(p["latest"]["link"])}" target="_blank" rel="noopener">'
                       f'{E(p["latest"]["title"])}</a> <span class="muted">{E(date_short(p["latest"]["published"]))}</span></td></tr>'
                       for p in players)
        body = (f'<div class="scroll"><table class="data plain"><thead><tr><th>Company or brand</th><th class="num">Headlines</th>'
                f'<th>Latest</th></tr></thead><tbody>{rows}</tbody></table></div>')
    else:
        body = '<p class="muted">Names appear once the daily model run has read this topic\'s headlines.</p>'
    if comps:
        body += ('<h3>Companies with IPO filings in this industry</h3><div class="cards">'
                 + "".join(b.company_card(data, d, "../") for d in comps) + '</div>')
    parts.append(section("players", "Leading players", body,
                         f"Ranked by how many business headlines in the last 12 months name them (share of voice, not market share). "
                         f"Names read from {named_done:,} of {named_all:,} headlines so far; each name is checked against its headline."))
    if getattr(data, "registry", None) is not None:
        from .companies import segment_section
        cs = segment_section(b, data.registry, t, YEAR_AGO)
        if cs:
            parts.append(cs)

    # Entrants and deals
    ent = "".join(f'<li><b>{E(e["name"])}</b>{paren(e["parent"])} · '
                  f'<a href="{E(e["article"]["link"])}" target="_blank" rel="noopener">{E(e["article"]["title"])}</a> '
                  f'<span class="muted">{E(date_short(e["article"]["published"]))} · {E(e["article"]["source"])}</span></li>'
                  for e in entrants)
    parts.append(section("entrants", "New entrants and deals",
                         (f'<h3>New entrants <small>{len(entrants)}</small></h3><ul class="plain">{ent}</ul>' if ent else
                          '<p class="muted">No new brand named yet.</p>')
                         + f'<h3>Funding, M&amp;A and IPOs <small>{len(deals)}</small></h3>' + news_list(deals, data),
                         "New entrants: brands the headline calls newly launched, a startup, or raising a seed / pre-seed / Series A round."))

    # Buying behaviour
    if drivers:
        chart = b.hbar_chart([(d["name"], d["papers"], f'{d["papers"]} papers') for d in drivers[:12]],
                             lambda x, short=False: f"{x:.0f}", "What the research says drives buying",
                             "number of papers whose findings name each factor")
        ev = "".join(f'<details class="more"><summary><b>{E(d["name"])}</b> · {d["papers"]} papers</summary>'
                     + "".join(f'<blockquote>“{E(s)}” <span class="muted">— <a href="{E(paper_url(p))}" target="_blank" rel="noopener">'
                               f'{E(authors_short(p))}, {p["year"] or ""}</a></span></blockquote>' for s, p in d["evidence"])
                     + '</details>' for d in drivers[:12])
    else:
        chart, ev = '<p class="muted">Not enough research findings yet.</p>', ""
    th = "".join(f'<li><a href="../theory/{k}.html"><b>{E(data.theories[k]["name"])}</b></a> '
                 f'<span class="muted">· {n} paper{"s" if n != 1 else ""}</span><br>{E(data.theories[k]["idea"])}</li>'
                 for k, n in theories.most_common(10) if k in data.theories)
    consumer_claims = [c for c in claims if c["kind"] == "consumer_behaviour"]
    parts.append(section("buying", "What drives buying behaviour",
                         chart + ev + (f'<h3>Theories that explain it</h3><ul class="theories">{th}</ul>' if th else "")
                         + (f'<h3>From industry reports in IPO filings</h3>{b.claims_html(consumer_claims, data, "../", show_company=True)}'
                            if consumer_claims else ""),
                         "Factors named in the key findings of the research papers below, with the sentences as evidence."))

    # Trends
    tr = []
    iv = s["interest_series"]
    if len(iv) >= 12:
        tr.append(b.line_chart({"Readers": iv}, lambda x, short=False: (f"{x / 1000:,.0f}k" if short and x >= 1000 else f"{x:,.0f}"),
                               "Reader interest per month",
                               f"readers of the English Wikipedia article '{s['article']}': global, not India-only; "
                               "a free stand-in for search interest (Google Trends refuses automated access)",
                               xlabel=lambda p: p[:4] if p.endswith("-01") else ""))
    years = (data.topic_files.get(t) or {}).get("years", {})
    yrs = sorted((y, c) for y, c in years.items() if 2010 <= int(y) <= NOW.year)
    if len(yrs) >= 3:
        tr.append(b.bar_chart(yrs, lambda x, short=False: f"{x:,.0f}", "Research published per year",
                              "papers matching the search, OpenAlex"))
    months = Counter(a["published"][:7] for a in arts if a["event"] != "buyer_guide")
    ms = sorted(months.items())[-12:]
    if len(ms) >= 3:
        tr.append(b.bar_chart([(datetime.strptime(m, "%Y-%m").strftime("%b %y"), c) for m, c in ms],
                              lambda x, short=False: f"{x:,.0f}", "News headlines per month",
                              "collected so far; history fills in as the daily run continues"))
    ctrend = [a for a in year_arts if a["query"] == "consumer" and a["event"] in ("other", "market")][:12]
    parts.append(section("trends", "Trends",
                         (f'<div class="grid2">{"".join(tr)}</div>' if tr else "")
                         + f'<h3>Consumer and market trend headlines</h3>{news_list(ctrend, data)}'))

    # Market size
    reports = sorted([a for a in year_arts if a["event"] == "market"]
                     + [a for a in L.reports.get(t, []) if a["published"] >= YEAR_AGO],
                     key=lambda a: a["published"], reverse=True)[:10]
    mk = ""
    if market:
        mk += b.facts_table(market, data, "../", rows_by="entity", who="Market or segment")
    if mwide:
        mk += (f'<details class="more"><summary>Industry-wide figures from filings ({len(mwide)})</summary>'
               f'{b.facts_table(mwide, data, "../", rows_by="entity", who="Market or segment")}</details>')
    if not mk:
        mk = '<p class="muted">No verified market figure yet: these come from IPO filings in this industry.</p>'
    parts.append(section("market", "Market size and growth",
                         mk + (f'<h3>Market news and reports</h3>{news_list(reports, data)}' if reports else ""),
                         "Figures are from the industry reports inside IPO filings, checked against the page. Market-research "
                         "press releases in the news are listed as headlines only; their numbers are not verified."))

    # Alternatives
    altc = "".join(f'<a class="card" href="{a}.html">{industry_icon(T[a]["industry"])}<div class="ct">{E(T[a]["name"])}</div>'
                   f'<div class="cs">{E(data.industries.get(T[a]["industry"], {}).get("name", ""))}</div>'
                   f'<div class="cn"><div><b>{len(L.papers[a])}</b><span>papers</span></div>'
                   f'<div><b>{sum(1 for x in L.articles.get(a, []) if x["published"] >= YEAR_AGO)}</b><span>headlines, 12m</span></div></div></a>'
                   for a in v.get("alt", []) if a in T)
    parts.append(section("alternatives", "Alternatives and competing categories",
                         f'<div class="cards">{altc}</div>' if altc else '<p class="muted">None listed.</p>',
                         "What a buyer could choose instead, for the same need (editorial list)."))

    # Research
    kinds = Counter(p.get("type") or "article" for p in papers)
    chips = ('<div class="chips" data-for="plist"><button class="chip on" data-k="">All</button>'
             + "".join(f'<button class="chip" data-k="{k}">{E(TYPE_NAMES.get(k, k))} ({n})</button>' for k, n in kinds.most_common())
             + '</div>') if len(kinds) > 1 else ""
    tf = data.topic_files.get(t) or {}
    parts.append(section("evidence", "How it has been studied", evidence_html(t, papers, L, data),
                         "The evidence behind the buying drivers: methods, sample sizes, places and people in the Indian "
                         "studies above, read from each abstract by fixed rules; and what the research has not covered yet."))
    parts.append(section("research", f"Research papers and theses ({len(papers)})",
                         ('<div class="filters"><input class="lf" data-for="plist" type="search" placeholder="Filter papers, e.g. trust, rural, Gen Z"></div>'
                          + chips + f'<ul class="papers" id="plist">{"".join(paper_item(p, data.theories) for p in papers)}</ul>')
                         if papers else '<p class="muted">Not collected yet; the daily run adds them.</p>',
                         f"Every paper on this topic and Indian consumers that passes the relevance checks, from "
                         f"{tf.get('found', 0):,} search matches (OpenAlex). Findings are copied word for word from each abstract."))

    # Filings
    fil = ""
    if claims:
        fil += f'<h3>About {E(v["name"].lower())}</h3>{b.claims_html(claims, data, "../", show_company=True)}'
    if wide:
        fil += (f'<details class="more"><summary>Industry-wide: {len(wide)} points about {E(ind["name"].lower())}</summary>'
                f'{b.claims_html(wide, data, "../", show_company=True)}</details>')
    parts.append(section("filings", "Consumer and market insights from IPO filings",
                         fil or f'<p class="muted">No company in {E(ind["name"])} has filed for an IPO since tracking began.</p>'))

    parts.append(section("regulation", "Regulation and policy", news_list(regs[:15], data),
                         "Headlines about regulators, rules, taxes, bans and labelling."))

    # Checklist
    chk = [("Market size and growth", len(market), "verified figures", "market"),
           ("Leading players", len(players), "companies named", "players"),
           ("New entrants", len(entrants), "in 12 months", "entrants"),
           ("Funding, M&A, IPOs", len(deals), "in 12 months", "entrants"),
           ("What drives buying", len(drivers), "factors found in research", "buying"),
           ("Consumer theories", len(theories), "theories", "buying"),
           ("Research depth", len(papers), "papers and theses", "research"),
           ("Substitutes", len([a for a in v.get("alt", []) if a in T]), "alternatives", "alternatives"),
           ("Regulation", len(regs), "headlines", "regulation"),
           ("Unit economics and financials", sum(1 for d in comps), "companies with filings", "players")]
    rows = "".join(f'<tr><td><a href="#{s}">{E(n)}</a></td><td class="num">{c:,}</td><td>{E(u)}</td>'
                   f'<td>{"<span class=ok>covered</span>" if c else "<span class=gap>gap</span>"}</td></tr>' for n, c, u, s in chk)
    parts.append(section("checklist", "Investor checklist",
                         f'<div class="scroll"><table class="data plain"><thead><tr><th>Question</th><th class="num">Items</th>'
                         f'<th></th><th>Status</th></tr></thead><tbody>{rows}</tbody></table></div>',
                         "What the database holds on each question a VC asks before investing. A gap means no source has it yet."))
    head = [x for x in parts if not x.startswith("<section")]
    body = [x for x in parts if x.startswith("<section")]
    return b.page(v["name"], "".join(head) + f'<div class="report">{tocnav}<div>{"".join(body)}</div></div>',
                  "../", "explore.html", updated)


def cat_id(v) -> str:
    return v["category"]


# ----------------------------------------------------------------- explore

def grouped_industries(data, L) -> list[tuple[str, list[str]]]:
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


def index_json(data, L: Links) -> dict:
    """Small index for search and the pickers on the Explore page."""
    T = data.products
    inds = [{"id": i, "name": data.industries[i]["name"], "group": g, "cats": L.by_industry[i]}
            for g, ids in grouped_industries(data, L) for i in ids]
    topics = {t: {"n": v["name"], "k": v["kind"][0], "i": v["industry"], "c": v["category"],
                  "p": v.get("products", []), "s": " ".join(v["terms"]),
                  "np": len(L.papers[t]), "nh": sum(1 for a in L.articles.get(t, []) if a["published"] >= YEAR_AGO)}
              for t, v in T.items()}
    return {"industries": inds, "topics": topics}


def explore_page(b, data, L: Links, updated) -> str:
    n_topics = len(data.products)
    return b.page("Explore", f"""<div class="hero"><div class="eyebrow">Explore</div>
<h1>Every product. <span class="grad">Everything an investor checks.</span></h1>
<p class="lede">Search a consumer product or fintech service to see what is happening, leading players and new entrants,
deals, what drives buying, trends, market size, alternatives and every research paper.</p>
<div class="search"><input id="ts" type="search" autocomplete="off" placeholder="Search shampoo, air fryer, UPI, craft beer…" aria-label="Search products">
<ul id="tsr" class="results" hidden></ul></div>
<p class="stats-line">{n_topics} topics · {sum(1 for v in data.products.values() if v["kind"] == "category")} categories ·
{sum(1 for v in data.products.values() if v["kind"] == "product")} products · {len(data.papers):,} research papers ·
{len(data.articles):,} headlines, growing daily</p></div>
<section><h2>{icon("search", "blue")}Or browse step by step</h2><div class="picker">
  <label>Industry<select id="ind"><option value="">Choose…</option></select></label>
  <label>Category<select id="cat" disabled><option value="">Choose…</option></select></label>
  <label>Product<select id="prod" disabled><option value="">Choose…</option></select></label>
  <button id="go" class="cta" disabled>Open</button>
</div></section>
{browse_html(data, L)}
<script>window.INDEX_URL = "assets/index.json";</script>
<script src="assets/explore.js?v={b.V}"></script>""", "", "explore.html", updated)


def browse_html(data, L: Links, root="") -> str:
    T, out = data.products, []
    for gname, ids in grouped_industries(data, L):
        cards = []
        for iid in ids:
            rows = "".join(f'<li><a href="{root}product/{c}.html"><b>{E(T[c]["name"])}</b></a>: '
                           + ", ".join(f'<a href="{root}product/{p}.html">{E(T[p]["name"])}</a>' for p in T[c]["products"])
                           + '</li>' for c in L.by_industry[iid])
            cards.append(f'<div class="card">{industry_icon(iid)}<a class="ct" href="{root}industry/{iid}.html">{E(data.industries[iid]["name"])}</a>'
                         f'<ul class="plain small">{rows}</ul></div>')
        out.append(f'<h2 class="group">{E(gname)}</h2><div class="cards wide">{"".join(cards)}</div>')
    return "".join(out)


# ----------------------------------------------------------------- deals feed and theories

def deals_page(b, data, L: Links, updated) -> str:
    T = data.products
    items = [a for a in L.reps if a["event"] in DEAL_EVENTS | {"launch"} and a["published"] >= YEAR_AGO]
    chips = ('<div class="chips" data-for="dl"><button class="chip on" data-k="">All</button>'
             + "".join(f'<button class="chip" data-k="{k}">{E(EVENT_NAMES[k])}</button>' for k in ("funding", "acquisition", "ipo", "launch"))
             + '</div>')
    lis = []
    for a in items[:1500]:
        topics = ", ".join(f'<a href="product/{t}.html">{E(T[t]["name"])}</a>' for t in a["all_topics"]
                           if t in T and not wrong_topic(a["title"], T[t]))
        rec = data.names.get(a["id"])
        who = ", ".join(E(n["name"]) for n in (rec or {}).get("names", []) if n["role"] == "subject")
        lis.append(f'<li data-k="{E(a["event"])}"><span class="tag ev-{E(a["event"])}">{E(EVENT_NAMES[a["event"]])}</span>'
                   f'<a href="{E(a["link"])}" target="_blank" rel="noopener">{E(a["title"])}</a>'
                   f'<div class="pm">{E(date_short(a["published"]))} · {E(a["source"])}{" · " + who if who else ""} · {topics}{also_html(a)}</div></li>')
    return b.page("Deals and launches", f'<div class="page-head">{icon("bolt", "green", "xl")}<h1>Deals and launches</h1></div>'
                  '<p class="lede">Funding rounds, acquisitions, IPOs and launches '
                  'across every product, last 12 months, newest first; Indian news only, one line per story. Updated daily.</p><section>'
                  '<div class="filters"><input class="lf" data-for="dl" type="search" placeholder="Filter, e.g. seed, L\'Oréal, haircare"></div>'
                  + chips + f'<ul class="news" id="dl">{"".join(lis)}</ul></section>', "", "deals.html", updated)


def _theory_stats(data, L: Links, tid):
    ps = L.theory_papers[tid]
    years = Counter(p["year"] for p in ps if p.get("year"))
    inds = Counter()
    prods = Counter()
    for p in ps:
        tops = L.paper_topics.get(p["id"], [])
        prods.update(t for t in tops if data.products[t]["kind"] == "product")
        inds.update({data.products[t]["industry"] for t in tops})
    return ps, years, inds, prods


def theory_page(b, data, L: Links, tid, updated) -> str:
    T = data.theories
    t = T[tid]
    ps, years, inds, prods = _theory_stats(data, L, tid)
    tf = getattr(data, "theory_files", {}).get(tid) or {}
    sem = tf.get("seminal")
    head = (f'<p class="crumb"><a href="../theories.html">Theory library</a> / {E(t["group"])}</p>'
            f'<h1>{E(t["name"])}</h1>'
            + (f'<p class="origin">Proposed by {E(t["origin"])}</p>' if t.get("origin") else ""))
    found = ""
    if sem:
        url = sem.get("doi") or f'https://openalex.org/{sem["id"]}'
        who = ", ".join(sem.get("authors") or [])
        found = (f'<div class="founding"><p class="eyebrow">Founding paper</p><a class="pt" href="{E(url)}" target="_blank" rel="noopener">'
                 f'{E(sem["title"])}</a><div class="pm">{E(who)}{", " if who else ""}{sem.get("year") or ""}'
                 f'{" · " + E(sem["venue"]) if sem.get("venue") else ""} · cited {sem.get("cited_by", 0):,}× (OpenAlex)</div></div>')
    idea = section("idea", "In plain words",
                   f'<div class="kv"><div><p class="eyebrow">The idea</p><p>{E(t["idea"])}</p></div>'
                   f'<div><p class="eyebrow">Why it matters to an investor</p><p>{E(t["so_what"])}</p></div></div>{found}')
    charts = []
    yrs = sorted((y, c) for y, c in years.items() if 2005 <= y <= NOW.year)
    if len(yrs) >= 3:
        charts.append(b.bar_chart([(str(y), c) for y, c in yrs], lambda x, short=False: f"{x:,.0f}",
                                  "Indian studies using it, per year", "papers in this database that name the theory"))
    allyrs = sorted((y, c) for y, c in (tf.get("years") or {}).items() if y.isdigit() and 2005 <= int(y) <= NOW.year)
    if len(allyrs) >= 3:
        charts.append(b.bar_chart(allyrs, lambda x, short=False: f"{x:,.0f}", "All matching research, per year",
                                  "every OpenAlex work matching the search (before relevance checks)"))
    if inds:
        charts.append(b.hbar_chart([(data.industries.get(i, {"name": i})["name"], n, "") for i, n in inds.most_common(10)],
                                   lambda x, short=False: f"{x:,.0f}", "Where it is applied, by industry",
                                   "papers linked to a product in each industry"))
    if prods:
        charts.append(b.hbar_chart([(data.products[x]["name"], n, "") for x, n in prods.most_common(10)],
                                   lambda x, short=False: f"{x:,.0f}", "Products studied with it", "papers per product"))
    parts = [idea]
    if charts:
        parts.append(section("data", "What the research shows", f'<div class="charts">{"".join(charts)}</div>',
                             f"{len(ps):,} Indian consumer studies in the database name this theory."))
    top = sorted(ps, key=lambda p: -p["cited_by"])[:40]
    recent = sorted(ps, key=lambda p: -(p.get("year") or 0))[:40]
    if ps:
        parts.append(section("papers", "Studies",
                             f'<div class="filters"><input class="lf" data-for="tp" type="search" placeholder="Filter studies, e.g. UPI, women, rural"></div>'
                             f'<h3>Most cited</h3><ul class="papers" id="tp">{"".join(paper_item(p, T) for p in top)}</ul>'
                             + (f'<details class="more"><summary>Newest studies</summary><ul class="papers">'
                                f'{"".join(paper_item(p, T) for p in recent)}</ul></details>' if len(ps) > 5 else ""),
                             "Key findings are sentences copied from each abstract."))
    else:
        parts.append(section("papers", "Studies", '<p class="muted">No Indian study in the database names it yet; '
                             'the theory search adds them over the coming days.</p>'))
    return b.page(t["name"], head + "".join(parts), "../", "theories.html", updated)


def theories_page(b, data, L: Links, updated) -> str:
    T = data.theories
    groups = defaultdict(list)
    for tid, t in T.items():
        groups[t["group"]].append(tid)
    tagged = {p["id"] for ps in L.theory_papers.values() for p in ps}
    founding = sum(1 for f in getattr(data, "theory_files", {}).values() if f.get("seminal"))
    figs = b.tiles([(str(len(T)), "theories", ""), (str(len(groups)), "groups", ""),
                    (f"{len(tagged):,}", "Indian studies that use one", ""), (str(founding), "founding papers linked", "")])
    ranked = sorted(T, key=lambda x: -len(L.theory_papers[x]))
    top = b.hbar_chart([(T[x]["name"], len(L.theory_papers[x]), T[x]["group"]) for x in ranked[:15] if L.theory_papers[x]],
                       lambda x, short=False: f"{x:,.0f}", "Most-used theories in Indian consumer research",
                       "studies in the database naming each theory")
    # theory groups x industries
    cell = Counter()
    for g, tids in groups.items():
        seen = defaultdict(set)
        for tid in tids:
            for p in L.theory_papers[tid]:
                for t in L.paper_topics.get(p["id"], []):
                    seen[data.products[t]["industry"]].add(p["id"])
        for i, ids in seen.items():
            cell[(g, i)] = len(ids)
    inds = [i for i, _ in Counter({i: sum(v for (g, j), v in cell.items() if j == i) for i in data.industries}).most_common() if _]
    grid = b.heat_table([(g, g) for g in sorted(groups, key=lambda g: -sum(cell[(g, i)] for i in inds))],
                        [(i, data.industries[i]["name"]) for i in inds], lambda g, i: cell[(g, i)],
                        title="Which ideas are studied where", note="Indian studies per theory group and industry (a study counts once per cell). "
                        "Empty cells are research gaps.")
    rows = []
    this = NOW.year
    for g in sorted(groups):
        for tid in sorted(groups[g], key=lambda x: -len(L.theory_papers[x])):
            ps = L.theory_papers[tid]
            ys = Counter(p.get("year") for p in ps)
            series = [ys.get(y, 0) for y in range(this - 9, this + 1)]
            spark = b.sparkline(series, 90, 22) if sum(series) >= 3 else ""
            rows.append(f'<tr><td><a href="theory/{tid}.html"><b>{E(T[tid]["name"])}</b></a><div class="pm">{E(T[tid]["idea"])}</div></td>'
                        f'<td class="left">{E(g)}</td><td class="left">{E(T[tid].get("origin", ""))}</td>'
                        f'<td class="num">{len(ps):,}</td><td>{spark}</td></tr>')
    table = ('<div class="filters"><input class="lf" data-for="tl" type="search" placeholder="Filter, e.g. trust, price, Kahneman"></div>'
             '<div class="scroll"><table class="data left"><thead><tr><th>Theory</th><th>Group</th><th>Proposed by</th>'
             f'<th class="num">Indian studies</th><th>Last 10 years</th></tr></thead><tbody id="tl">{"".join(rows)}</tbody></table></div>')
    body = (f'<div class="page-head">{icon("bulb", "yellow", "xl")}<div><p class="eyebrow">Theory library</p><h1>Why Indian consumers buy</h1></div></div>'
            '<p class="lede">The consumer-behaviour, decision and adoption theories used in research on Indian buyers: '
            'what each says in plain words, who proposed it, its founding paper, and the Indian studies that apply it.</p>'
            + figs + section("overview", "The research at a glance", f'<div class="charts">{top}</div>{grid}')
            + section("all", "All theories", table))
    return b.page("Theory library", body, "", "theories.html", updated)


def write_all(b, data, out, updated) -> dict:
    from .. import momentum
    L = Links(data)
    L.mom = momentum.compute(data, L)
    data.mom = L.mom
    data.reps = L.reps
    data.links = L
    from . import companies
    data.registry = companies.write_all(b, data, L, out, updated, YEAR_AGO)
    (out / "product").mkdir(exist_ok=True)
    for t in data.products:
        (out / f"product/{t}.html").write_text(topic_page(b, data, L, t, updated), encoding="utf-8")
    (out / "explore.html").write_text(explore_page(b, data, L, updated), encoding="utf-8")
    (out / "theories.html").write_text(theories_page(b, data, L, updated), encoding="utf-8")
    (out / "theory").mkdir(exist_ok=True)
    for tid in data.theories:
        (out / f"theory/{tid}.html").write_text(theory_page(b, data, L, tid, updated), encoding="utf-8")
    (out / "deals.html").write_text(deals_page(b, data, L, updated), encoding="utf-8")
    (out / "assets" / "index.json").write_text(json.dumps(index_json(data, L), ensure_ascii=False, separators=(",", ":")),
                                               encoding="utf-8")
    return {"products": len(data.products), "papers": len(data.papers), "links": L}
