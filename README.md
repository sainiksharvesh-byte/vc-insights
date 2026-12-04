# VC Insights: India D2C & Fintech

**Website:** https://sainiksharvesh-byte.github.io/vc-insights/ (rebuilt automatically after every
collect and extract run; build it locally with `python -m pipeline.site.build`, then
`python -m http.server 8000 -d site`).

A free research engine for working VCs. It collects data, filings and research, pulls out
individual facts, checks them against each other, and turns them into insights where
every number links back to its source.

```
COLLECT  →  EXTRACT  →  VERIFY & COMBINE  →  GENERATE INSIGHTS  →  PRESENT
 (built)
```

## What works today

| Collector | Source | How | Output |
|---|---|---|---|
| `upi` | data.gov.in (MeitY) | Official API | Yearly UPI volume and value FY17 to FY23, plus Apr–Jun 2023 |
| `upi` | NPCI monthly stats | **Inbox**: you download, the tool parses | Monthly UPI volume and value |
| `sebi` | SEBI draft offer documents | Polite read of the public listing, daily | Every DRHP / UDRHP / addendum with company, date, type, PDF link |
| `papers` | OpenAlex (open scholarly index) | Official API; new papers every 30 days, full re-search every 180 | Research papers on Indian consumers of each product, key findings quoted from the abstract, theories named, papers per year |
| `news` | Google News RSS (India edition) | Two searches per product, daily | Headline, source, date, link and event type (funding, launch, acquisition, IPO, results, regulation …). No article text |

## The product database (website → Explore)
Search for a product (e.g. "shampoo") or pick **industry → category → product**. Each product page shows:

| Section | Where it comes from |
|---|---|
| What's happening | Latest business and consumer headlines for the product |
| Leading players | Companies named most often in business headlines in the last 12 months (share of attention, **not market share**) |
| New entrants and deals | Brands described as new in launch/funding headlines; funding, acquisitions, IPOs |
| What drives buying | Drivers (price, ingredients, trust, reviews …) counted across research papers' findings, with the sentences as evidence |
| Trends | Research papers per year, headlines per month, consumer-trend headlines |
| Market size, IPO filings | IPO filings in the product's industry |
| Alternatives | Substitute and competing products (`alt` in `config/taxonomy.toml`) |
| Research | Every paper found, with key findings and the theories it uses |
| Investor checklist | What the page covers and what a VC still has to find out privately |

- 310 topics: 50 categories and 260 products across beauty, fashion, food, beverages, health, home,
  electronics, kids, pets, services and fintech (`config/taxonomy.toml`). Add a product with one line;
  its papers and news are fetched on the next run.
- Key findings are sentences copied **unchanged** from each abstract; nothing is paraphrased by AI.
- Company names come from a free AI model on GitHub (`news.yml`), kept only if printed in the headline.
- `python -m pipeline.run collect papers --products shampoo,upi` refreshes chosen products.
- OpenAlex gives each IP address a free $0.10/day budget (about 30 products a day) without a key. A free
  personal key (openalex.org/settings/api, $1/day) can be added as the `OPENALEX_API_KEY` GitHub secret; then
  every product is covered in one run.
- Papers and news are stored as text files (`data/research/`, `data/news/`), split by month or shard, so
  daily commits stay small and two runs merge cleanly.
- Private numbers (exact market share, unit economics of unlisted brands) are not on the free web; the
  page says so rather than guessing.

## Setup

```powershell
pip install -r requirements.txt
python -m unittest discover tests
python -m pipeline.run collect
python -m pipeline.run status
```

- `python -m pipeline.run collect upi`: run a single collector
- `python -m pipeline.run collect sebi --download-pdfs`: also download PDFs of filings tagged fintech/D2C (they are large)

Everything is stored in `data/insights.db` (SQLite). The tables are `sources`, `documents`,
`facts`, `entities`, `insights` and `runs`.

### NPCI monthly data (manual inbox)
NPCI blocks automated requests, and this project doesn't try to get around that. Once a
month, open NPCI's UPI product statistics page in your browser, download or copy the
monthly table, and save it as `.csv` or `.xlsx` in `data/inbox/npci_upi_monthly/`. The next
`collect upi` run reads it. Column units such as "Volume (in Mn)" or "Value (in Cr.)" are
detected and converted.

### data.gov.in key
The code falls back to data.gov.in's public sample key, which is limited to 10 records per
call. Get a free personal key at data.gov.in and set it as `DATA_GOV_IN_KEY`, either as an
environment variable or as a GitHub secret.

## Running it free, every day (on GitHub, not your laptop)
| Workflow | When | What it does |
|---|---|---|
| `collect.yml` | 07:00 IST daily | SEBI filings, research papers, news for every product, then a health check (`python -m pipeline.health`) that fails the run if a source stops working |
| `news-collect.yml` | every 2 hours | News for the next ~40 products (least recently searched first). Google refuses after ~80 quick searches, so the 310 products are spread over the day |
| `news.yml` | 08:00 IST daily | Free AI model (Ollama on GitHub, split across parallel jobs) names the companies in new business headlines |
| `extract.yml` | 09:00 IST daily | Installs Ollama on GitHub's server, gives each new DRHP a quick sector check, and runs full metric extraction for fintech / D2C / consumer brands (time budget 5 h) |
| `site.yml` | after each of the above | Rebuilds the website. The health report is on the Method page |

Each saves by merging with what is already on GitHub, so runs never overwrite each other.
To extract specific filings on demand: **Actions → extract → Run workflow**, then enter
document ids (e.g. `25`).

Why GitHub and not the laptop: sustained local-model runs made the laptop power off. On
GitHub the work costs nothing and the laptop does nothing. Public repositories get
unlimited free Actions minutes; private ones get a monthly quota that daily extraction
would use up.

**UPI runs on your laptop, not GitHub.** data.gov.in refuses connections from GitHub's US
servers, and the NPCI inbox files live on your machine. It takes seconds and uses no AI:
```powershell
git pull
python -m pipeline.run collect upi
git add data/insights.db
git commit -m "data: upi"
git push
```

Otherwise let GitHub own the database: pull before looking at results locally, and don't run
`collect`/`extract` locally and push, or the two copies will conflict.

## Rules the pipeline follows
- **No bypassing blocks.** If a site refuses scripts (403 or a firewall page), the run stops
  and that source becomes a manual inbox source.
- **Every fact is traceable.** Each fact records its document, page or table, extraction
  method, and the raw row it came from.
- **Sources are graded** (tier 1 = regulator/government … tier 5 = media). When facts
  conflict, tier and agreement between sources decide confidence.
- **Suspicious datasets are excluded, with the reason recorded.** For example, a data.gov.in
  dataset titled "Total UPI" reports ~1.5M transactions for FY26, which is clearly a subset
  (see `config/sources.toml`).

## Extraction (built)
`pipeline/extract/`: picks the ~10 most metric-dense pages of a DRHP, asks a local model
(Ollama, `qwen3.5:9b`) for facts, then checks each one without trusting the model:
- the printed number must be on that page, or the fact is rejected;
- the label and unit must fit the metric (e.g. "net interest margin" must mention interest
  and be a %), or the fact is kept under the label the filing prints.

## What the finished tool shows
Pick a company or product and see, on one page:

| Section | Where it comes from |
|---|---|
| Industry, market size, CAGR, forecasts | DRHP "Industry Overview" chapter (commissioned research reports) |
| Business model, revenue streams, channels | DRHP "Our Business" overview |
| Unit economics (AOV, repeat rate, CAC, contribution margin, take rate …) | DRHP KPI tables |
| Competitors, side by side | DRHP peer benchmarking tables and "Basis for Offer Price" |
| What competitors are doing | New filings, plus news later |
| Consumer behaviour in the category | Industry chapter statements, government surveys (MOSPI, RBI), Google Trends |
| Theories that explain it | Curated theory library, linked to research papers (OpenAlex) |

Plus **industry pages** (e.g. "Indian full-service dining", "digital lending") and a
**theory library**. Unit economics are only public for companies that file with SEBI or
are listed; for others the site shows peer-based estimates, labelled as such, never
invented numbers.

## Next steps
1. Review the first cloud extraction run for accuracy.
2. Industry-chapter extraction: market numbers, consumer-behaviour statements, peer tables.
3. Website: industry → company → competitors pages, auto-built on GitHub Pages.
4. Theory library with papers; more collectors (AMFI, Sahamati, RBI PSI, MOSPI HCES, OpenAlex,
   Google Trends).
5. Verification layer (cross-source checks) and insight cards.
