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
| `papers` | OpenAlex (open scholarly index) | Official API, each product refreshed monthly | Research papers on Indian consumers of each product, key findings quoted from the abstract, theories named |

## The research database (website → Explore)
Pick an **industry**, then a **product**, and see everything linked to it:

| What | Where it comes from |
|---|---|
| Research papers on how Indian consumers buy or adopt the product | OpenAlex search per product (`config/products.toml`) |
| Theories that explain the behaviour (TAM, UTAUT, perceived risk, brand equity …) | Named in the papers' abstracts (`config/theories.toml`, with plain-English summaries) |
| Consumer insights, market size and CAGR | IPO filings in the product's industry that name the product (or industry-wide) |
| Companies, business models, unit economics, competitors | IPO filings in the industry |

- 77 products in 25 industries (fintech, D2C and consumer brands, consumer services). Add a product by adding
  a few lines to `config/products.toml`; its papers are fetched on the next run.
- Key findings are sentences copied **unchanged** from each abstract; nothing is paraphrased by AI.
- `python -m pipeline.run collect papers --products beer,upi` refreshes chosen products.
- OpenAlex gives each IP address a free $0.10/day budget (~90 searches) without a key. A free personal
  key (openalex.org/settings/api, $1/day) can be added as the `OPENALEX_API_KEY` GitHub secret.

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
| `collect.yml` | 07:00 IST daily | Runs the collectors (UPI, SEBI) |
| `extract.yml` | 09:00 IST daily | Installs Ollama on GitHub's server, gives each new DRHP a quick sector check, and runs full metric extraction for fintech / D2C / consumer brands (time budget 5 h) |

Both commit `data/insights.db` back to the repo and never run at the same time.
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
