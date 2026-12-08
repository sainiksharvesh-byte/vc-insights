"""About: what the tool is, who it is for, what is inside, how each page works, every source and its limits."""
from __future__ import annotations

import html

E = html.escape


def _n(x) -> str:
    return f"{x:,}"


def _listed(c) -> bool:
    w = c["wd"] or {}
    return bool(w.get("exchange") or w.get("tickers") or c.get("nse"))


def about_page(b, data, updated) -> str:
    T = data.products
    R = getattr(data, "registry", None)
    n_prod = sum(1 for t in T.values() if t["kind"] == "product")
    n_cat = sum(1 for t in T.values() if t["kind"] == "category")
    n_ind = len({t["industry"] for t in T.values()})
    cos = [c for c in R.cos.values() if c["industry"]] if R else []
    n_fin = sum(1 for c in cos if c.get("years"))
    n_packs = sum(len(v) for c in cos for v in c["shelf"].values())
    n_st = sum(1 for c in cos if c["sharktank"])
    n_deals = sum(len(c["deals"]) for c in cos)
    n_listed = sum(1 for c in cos if _listed(c))
    counts = [
        (_n(n_prod), f"products in {n_cat} categories and {n_ind} industries"),
        (_n(len(cos)), "companies and brands, each with a profile"),
        (_n(n_listed), "listed companies"), (_n(n_fin), "companies with reported financials"),
        (_n(n_deals), "deals read from headlines"), (_n(n_st), "Shark Tank India brands"),
        (_n(n_packs), "packs on Indian shelves"), (_n(len(data.articles)), "Indian news headlines"),
        (_n(len(data.papers)), "research papers"), (_n(len(data.theories)), "consumer-behaviour theories"),
    ]
    tiles = b.tiles([(v, l, "") for v, l in counts])

    pages = [
        ("index.html", "Overview", "What is heating up across all products: attention and news momentum ranked, the latest deals, "
         "the database at a glance and every industry."),
        ("explore.html", "Explore", "Pick an industry, then a product, and open its page. Every product page is a full research "
         "note, laid out the same way: the story so far, what is happening, leading players, all companies operating, new "
         "entrants and deals, what drives buying (from research), trends, market size, alternatives, research papers, IPO "
         "filings, regulation and an investor checklist. Each also shows how its research was done (methods, sample "
         "sizes, places and people studied, and what is missing) and offers downloads: references for Zotero, Mendeley or "
         "EndNote (BibTeX, RIS) and a research memo starter (Markdown) assembled from the page."),
        ("companies.html", "Companies", "The screener: every company and brand in the database in one sortable table. Filter by "
         "industry, status, founding year, revenue, profit or loss, valuation, money raised, employees, news attention, and by "
         "whether it has financials, recent funding, a Shark Tank pitch, packs on shelves or an NSE listing. Choose columns and "
         "download what you see as CSV."),
        ("companies.html", "Company profiles", "One page per company with a quote strip (status, founded, headquarters, revenue, "
         "profit or loss, growth, valuation, money raised, employees, packs, news) and tabs: Overview (key insights written from "
         "the figures, profile facts, charts), Financials (revenue, profit, loss, EBITDA by fiscal year, each linked to its "
         "headline), Funding & deals (rounds, amounts, investors, Shark Tank asks and deals, investments it made), Products "
         "(packs on shelves), Peers (revenue ranking and every competitor in its main product), News and Research."),
        ("investors.html", "Investors", "Every investor named in a funding headline: deals, companies backed, industries, rounds "
         "and the funds they invest alongside. Find who is active in a space or build a list of funds to pitch."),
        ("opportunities.html", "Opportunity radar", "Every product placed by stated rules into white space (demand rising, little "
         "capital), emerging, hot and funded, crowded, cooling or steady, with the signals behind each placement."),
        ("gaps.html", "Research gaps", "For students and researchers: products where business activity outruns research, "
         "thesis questions assembled from what existing studies leave out, and how Indian consumer research is done."),
        ("watchlist.html", "Watchlist", "Star any product or company; the list stays in your browser and can be exported."),
        ("industries.html", "Industries", "Each industry with its products, companies table, deals, filings and research."),
        ("deals.html", "Deals", "Every funding, M&A and IPO headline, with round, amount, valuation and investors read from it."),
        ("theories.html", "Theories", "125 consumer-behaviour theories, each with its origin, founding paper, the Indian studies "
         "that use it and a heat map of where it applies across industries."),
        ("insights.html", "Filing insights", "Figures and statements read from IPO filings (DRHPs), each checked against the "
         "page it came from: market sizes, unit economics, peer tables."),
        ("pipeline.html", "IPO pipeline", "Consumer and fintech companies that have filed to list."),
        ("method.html", "Method", "How each number is made, the daily health check of every source, and what is not covered."),
    ]
    pages_html = "".join(f'<tr><td><a href="{h}"><b>{E(n)}</b></a></td><td>{E(d)}</td></tr>' for h, n, d in pages)

    sources = [
        ("Google News RSS (India edition)", "Headlines, outlet, date and link for every product (articles are not downloaded); "
         "results headlines for financials; a deeper year of brand headlines per product.", "Every 2 hours, in small rounds",
         "Only what headlines say; coverage favours companies the press writes about."),
        ("OpenAlex", "Research papers on Indian consumers for every product and theory, with abstracts and citations.",
         "Daily", "Free daily budget; some papers lack abstracts."),
        ("Wikidata", "Company facts: description, founders, CEO, headquarters, parent, subsidiaries, listing, ISIN, employees, "
         "revenue with year.", "Daily, each company every 30 days", "Thin for young private companies."),
        ("Wikipedia", "Company articles under Indian company categories (placing each in an industry); Shark Tank India pitches; "
         "reader interest (pageviews) per product.", "Monthly / daily", "Only companies with an article."),
        ("Open Food Facts, Open Beauty Facts, Open Products Facts, Open Pet Food Facts",
         "Every pack sold in India in 168 products: brand, maker, size, labels.", "Every 6 hours, each product every 30 days",
         "What volunteers have scanned; counts packs, not sales."),
        ("NSE equity lists", "Every company listed on the NSE main board and the SME platform.", "Daily", "Names only; "
         "industry comes from the other sources."),
        ("SEBI", "IPO filings (DRHPs): market sizes, unit economics and peer tables, read and checked page by page.",
         "Daily", "Only companies that have filed."),
        ("data.gov.in", "UPI volumes.", "Run locally", "Refuses connections from GitHub's servers."),
        ("Brand directory", "A compiled list of about 1,050 Indian companies, brands and platform private labels across the "
         "25 industries: owner group, offering, type, origin, sales channels and the lists each appears in. Every brand in it "
         "has a page, and each is looked up on Wikidata and searched by name in the news.",
         "When the list is updated", "Descriptive only; its market-size figures are not shown because they carry no source links."),
    ]
    src_html = "".join(f'<tr><td><b>{E(a)}</b></td><td>{E(b_)}</td><td>{E(c)}</td><td>{E(d)}</td></tr>' for a, b_, c, d in sources)

    body = f"""
<div class="page-head"><div><p class="eyebrow">About</p><h1>A free research terminal for India's consumer and fintech markets</h1></div></div>
<p class="lede">India Consumer &amp; Fintech Insights is a free, open research database for venture investors. It maps every
consumer product and fintech segment in India, from shampoo and ice cream to UPI and gold loans, and every company
operating in each: who they are, what they sell, how they are doing, who funded them and what the research says about
the buyers. Everything is collected automatically from free, public sources, refreshed every day, and every item links
to where it came from.</p>
{tiles}
<section id="for"><h2>Who it is for and what it answers</h2>
<ul class="insights">
<li><b>Mapping a category</b>: who are all the players in makhana, period care or credit on UPI; who is new; who is
getting the attention; what is the market size; what substitutes compete for the same need.</li>
<li><b>Diligencing a company</b>: its revenue, profit or loss and growth by year, every funding round and investor,
valuation marks, Shark Tank ask, packs on shelves, news momentum, peers ranked by revenue.</li>
<li><b>Understanding the buyer</b>: what drives purchase in each product according to Indian studies, and which
consumer-behaviour theories explain it, with the papers.</li>
<li><b>Sourcing</b>: screen thousands of companies by industry, size, profitability, funding and attention; download
the list as CSV.</li>
<li><b>Finding white space</b>: the opportunity radar shows where demand is rising before capital arrives, and where the
field is already crowded.</li>
<li><b>Writing a thesis or paper</b>: the research-gaps page shows under-studied products, untested theories and missing
methods, places and people, with references ready to import.</li>
</ul></section>
<section id="pages"><h2>How the site is organised</h2>
<div class="scroll"><table class="data left"><tbody>{pages_html}</tbody></table></div></section>
<section id="sources"><h2>Where the data comes from</h2>
<p class="muted">Only free, public sources, through their official interfaces. Sites that refuse automated access
(quick-commerce apps, NPCI, RBI's website) are not scraped.</p>
<div class="scroll"><table class="data left"><thead><tr><th>Source</th><th>What is taken</th><th>Refresh</th><th>Limits</th></tr></thead>
<tbody>{src_html}</tbody></table></div></section>
<section id="numbers"><h2>How the numbers are made</h2>
<ul class="insights">
<li><b>Fixed rules first.</b> Deal terms, financials, Shark Tank valuations and every chart are computed by fixed,
tested rules from the source text, never invented. A free AI model (run on GitHub, not a paid API) is used only to name
the companies in headlines and to write short summaries from numbered facts, each checked against its source.</li>
<li><b>Financials</b> come from results headlines that report companies' filings (Entrackr, Inc42, Moneycontrol, ET and
others). Fiscal years end in March: FY26 is April 2025 to March 2026. Check the filing before relying on a figure.</li>
<li><b>Valuation</b> is the latest stated in a funding headline, or implied by a Shark Tank deal (amount ÷ equity).
US$ figures convert at a fixed ₹85.</li>
<li><b>Leading players</b> are ranked by share of voice in business news, not market share; nobody publishes free
market-share data.</li>
<li><b>Packs on shelves</b> count products listed in open barcode databases, not sales.</li>
</ul></section>
<section id="limits"><h2>What it does not have</h2>
<ul class="insights">
<li>Sales or market share by brand, and quick-commerce rankings: no free source has them.</li>
<li>Financials for companies the press has not reported on; most small private brands file accounts with the
Ministry of Corporate Affairs, which charges for them.</li>
<li>Cap tables and term sheets.</li>
</ul></section>
<section id="built"><h2>How it is built</h2>
<p>The code is open (<a href="https://github.com/sainiksharvesh-byte/vc-insights">github.com/sainiksharvesh-byte/vc-insights</a>).
Collectors run on GitHub Actions on a schedule, save plain text files to the repository, and a build turns them into this
static site. A daily health check reports on every source on the <a href="method.html">Method</a> page. Updated {E(updated)}.</p></section>
"""
    return b.page("About", body, "", "about.html", updated)
