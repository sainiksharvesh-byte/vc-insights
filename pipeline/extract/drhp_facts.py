"""Pull company metrics out of a DRHP with a local model, and check every one.

For each selected page the model returns facts with the value copied exactly as
printed. A fact is kept only if that printed number really appears on that page.
Anything the model invents or misreads is rejected and counted.
"""
from __future__ import annotations

import json
import re
import time

from ..db import now, upsert_fact
from ..config import load_settings
from ..periods import parse_filing_period
from .llm import LocalLLM
from .pdftext import load_pages, select_pages

METRICS = [
    # P&L
    "revenue_from_operations", "total_income", "revenue_growth", "gross_margin", "ebitda",
    "ebitda_margin", "pat", "pat_margin", "roce", "roe",
    # valuation (the "Basis for Offer Price" section)
    "eps", "pe_ratio", "return_on_net_worth", "nav_per_share", "ev_to_ebitda", "price_to_sales",
    # consumer / D2C
    "gmv", "number_of_customers", "repeat_customer_rate", "average_order_value",
    "customer_acquisition_cost", "marketing_spend_pct_revenue", "contribution_margin",
    "number_of_stores", "same_store_sales_growth", "online_revenue_share",
    # fintech
    "aum", "loan_book", "disbursements", "gnpa", "nnpa", "net_interest_margin", "tpv", "take_rate",
    "number_of_merchants", "number_of_transactions",
    # market
    "market_size", "market_cagr", "market_share",
    "other",
]
UNITS = ["INR crore", "INR million", "INR lakh", "INR billion", "INR", "percent", "count",
         "times", "days", "other"]
SECTORS = ["fintech", "d2c", "consumer_brand", "consumer_services",
           "b2b_manufacturing", "b2b_services", "energy_infrastructure", "other"]

FACTS_SCHEMA = {
    "type": "object",
    "properties": {"facts": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "subject": {"type": "string"},
            "metric": {"type": "string", "enum": METRICS},
            "metric_label": {"type": "string"},
            "value_as_written": {"type": "string"},
            "value": {"type": "number"},
            "unit": {"type": "string", "enum": UNITS},
            "period": {"type": "string"},
            "quote": {"type": "string"},
        },
        "required": ["subject", "metric", "metric_label", "value_as_written", "value", "unit",
                     "period", "quote"],
    }}},
    "required": ["facts"],
}

SECTOR_SCHEMA = {
    "type": "object",
    "properties": {
        "sector": {"type": "string", "enum": SECTORS},
        "business_summary": {"type": "string"},
    },
    "required": ["sector", "business_summary"],
}

SYSTEM = """You extract financial and operating metrics from one page of an Indian IPO \
filing (DRHP). Rules:
- Only use numbers printed on THIS page. Never calculate, estimate or use outside knowledge.
- value_as_written: copy the number exactly as printed, e.g. "1,065.64" or "47.29".
- value: the same number as a plain number. Negative numbers shown in brackets, e.g. (54), are -54.
- unit: take it from the table header or sentence (e.g. "₹ million" -> "INR million", "%" -> "percent").
- period: as printed, e.g. "Fiscal 2026", "three months ended June 30, 2026", "as of March 31, 2026".
- subject: the company the number belongs to. Use "{company}" for the issuer. For peer \
companies or markets, use their name exactly as printed on this page.
- metric_label: the label exactly as printed in the filing, e.g. "Return on Net Worth (RoNW)". \
For a share, say what it is a share of, e.g. "Share of India beer market by volume".
- unit: counts printed "in millions" are "other", never INR. Per-unit amounts (per case, \
per order, per share) are "INR".
- metric: pick a list item ONLY if it means exactly the same thing as the printed label. \
"Return on Net Worth" is return_on_net_worth, not net_interest_margin. "P/E ratio" is \
pe_ratio, not average_order_value. If nothing matches exactly, use "other".
- quote: the shortest phrase from the page that contains the number and its label.
- Prefer key performance indicators, unit economics and market data over routine line items.
- Return at most 25 facts: the latest periods and the most important metrics first.
- If the page has no useful metrics, return an empty list."""


# ----------------------------------------------------------------- verification

_NUM_RE = re.compile(r"\(?-?\d[\d,]*(?:\.\d+)?\)?")


def _norm_number(s: str) -> str | None:
    s = s.strip().replace(",", "").replace("₹", "").replace("%", "").replace(" ", "")
    s = s.strip("()").lstrip("-")
    if not re.fullmatch(r"\d+(?:\.\d+)?", s):
        return None
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s.lstrip("0") or "0"


def numbers_on_page(text: str) -> set[str]:
    return {n for n in (_norm_number(m) for m in _NUM_RE.findall(text)) if n}


def note_reject(stats: dict, page: int, reason: str, item: dict, keep: int = 8) -> None:
    """Keep a few rejected answers in the run's stats, so a check that is too strict (or a
    model habit) shows up in the log instead of only as a count."""
    ex = stats.setdefault("reject_examples", [])
    if len(ex) < keep:
        ex.append({"page": page, "reason": reason,
                   **{k: str(item.get(k, ""))[:80] for k in ("metric", "value_as_written", "value", "quote")}})


def written_number(s: str) -> str | None:
    """The single number in what the model copied, e.g. "₹2.3 trillion" -> "2.3", "~45%" -> "45".
    Two numbers (a range like "12-15%") is not one value, so None."""
    n = _norm_number(s or "")
    if n is not None:
        return n
    found = [x for x in (_norm_number(m) for m in _NUM_RE.findall(s or "")) if x]
    return found[0] if len(found) == 1 else None


def verify_fact(fact: dict, page_text: str, page_numbers: set[str]) -> tuple[bool, str]:
    """Return (keep, reason). A fact is kept only if its printed number is on the page."""
    written = written_number(fact.get("value_as_written", ""))
    if written is None:
        return False, "value_as_written is not a number"
    if written not in page_numbers:
        return False, "number not found on page"
    try:
        if abs(abs(float(written)) - abs(float(fact["value"]))) > 1e-6 * max(1.0, abs(float(written))):
            return False, "value does not match value_as_written"
    except (TypeError, ValueError):
        return False, "value is not numeric"
    page_words = set(re.findall(r"[a-z]{3,}", page_text.lower()))
    quote_words = re.findall(r"[a-z]{3,}", fact.get("quote", "").lower())
    if quote_words and sum(w in page_words for w in quote_words) / len(quote_words) < 0.7:
        return True, "number verified; quote paraphrased"
    return True, "verified"


# ----------------------------------------------------------------- label check
#
# The number check proves a number is on the page, not that it was filed under the
# right heading. A small model will sometimes put a real number in the wrong bucket
# (e.g. "Return on Net Worth" as net_interest_margin). These rules catch that without
# trusting the model: the label/quote must contain a matching word and the unit must
# fit the metric. If not, the fact is kept under the label printed in the filing.

METRIC_WORDS = {
    "revenue_from_operations": ["revenue", "sales", "income from operations"],
    "total_income": ["total income"],
    "revenue_growth": ["growth", "increase", "grew", "cagr", "y-o-y", "yoy"],
    "gross_margin": ["gross"],
    "ebitda": ["ebitda"],
    "ebitda_margin": ["ebitda"],
    "pat": ["profit", "pat"],
    "pat_margin": ["profit", "pat"],
    "roce": ["roce", "capital employed"],
    "roe": ["roe", "return on equity"],
    "eps": ["eps", "earnings per share", "earning per share"],
    "pe_ratio": ["p/e", "price to earning", "price/earning", "price-earning", "pe ratio"],
    "return_on_net_worth": ["net worth", "ronw"],
    "nav_per_share": ["net asset value", "nav", "book value"],
    "ev_to_ebitda": ["ev/ebitda", "enterprise value"],
    "price_to_sales": ["price to sales", "p/s", "price/sales", "market cap"],
    "gmv": ["gmv", "merchandise value"],
    "number_of_customers": ["customer", "user", "guest", "consumer"],
    "repeat_customer_rate": ["repeat", "retention"],
    "average_order_value": ["order value", "aov", "ticket", "spend per", "per cover", "per order"],
    "customer_acquisition_cost": ["acquisition"],
    "marketing_spend_pct_revenue": ["marketing", "advertis", "promotion"],
    "contribution_margin": ["contribution"],
    "number_of_stores": ["store", "outlet", "restaurant", "branch", "location"],
    "same_store_sales_growth": ["same store", "same-store", "sssg", "like-for-like", "like for like"],
    "online_revenue_share": ["online", "delivery", "digital", "e-commerce", "ecommerce"],
    "aum": ["aum", "assets under management"],
    "loan_book": ["loan", "advances", "book"],
    "disbursements": ["disburs"],
    "gnpa": ["gnpa", "gross npa", "gross non"],
    "nnpa": ["nnpa", "net npa", "net non"],
    "net_interest_margin": ["interest"],
    "tpv": ["tpv", "payment value"],
    "take_rate": ["take rate"],
    "number_of_merchants": ["merchant"],
    "number_of_transactions": ["transaction"],
    "market_size": ["market", "industry", "size"],
    "market_cagr": ["cagr", "growth", "grow"],
    "market_share": ["share"],
    "penetration": ["penetrat"],
    "segment_size": ["market", "segment", "size", "industry"],
    "per_capita_spend": ["per capita", "per person", "per household", "per head", "spend"],
}

PERCENT_METRICS = {"revenue_growth", "gross_margin", "ebitda_margin", "pat_margin", "roce", "roe",
                   "return_on_net_worth", "repeat_customer_rate", "marketing_spend_pct_revenue",
                   "same_store_sales_growth", "online_revenue_share", "gnpa", "nnpa",
                   "net_interest_margin", "take_rate", "market_cagr", "market_share", "penetration"}
MONEY_METRICS = {"revenue_from_operations", "total_income", "ebitda", "pat", "eps", "nav_per_share",
                 "gmv", "average_order_value", "customer_acquisition_cost", "aum", "loan_book",
                 "disbursements", "tpv", "market_size", "segment_size", "per_capita_spend"}
TIMES_METRICS = {"pe_ratio", "ev_to_ebitda", "price_to_sales"}
COUNT_METRICS = {"number_of_customers", "number_of_stores", "number_of_merchants",
                 "number_of_transactions"}


def check_label(fact: dict) -> tuple[dict, str | None]:
    """Return (fact, note). If the metric doesn't fit, the fact becomes metric='other'."""
    metric = fact["metric"]
    if metric == "other":
        return fact, None
    text = f"{fact.get('metric_label', '')} {fact.get('quote', '')}".lower()
    unit = fact.get("unit", "")
    problem = None
    words = METRIC_WORDS.get(metric)
    if words and not any(w in text for w in words):
        problem = f"label does not match {metric}"
    elif metric in PERCENT_METRICS and unit != "percent":
        problem = f"{metric} must be a percent, got {unit}"
    elif metric in MONEY_METRICS and not unit.startswith(("INR", "USD")):
        problem = f"{metric} must be money (INR or USD), got {unit}"
    elif metric in TIMES_METRICS and unit != "times":
        problem = f"{metric} must be a multiple (times), got {unit}"
    elif metric in COUNT_METRICS and unit not in ("count", "other"):
        problem = f"{metric} must be a count, got {unit}"
    if problem is None:
        return fact, None
    return {**fact, "metric": "other", "model_metric": metric}, f"relabelled: {problem}"


# ----------------------------------------------------------------- units

TO_CRORE = {"INR crore": 1.0, "INR million": 0.1, "INR lakh": 0.01, "INR billion": 100.0, "INR": 1e-7}


PER_UNIT_METRICS = {"eps", "nav_per_share", "average_order_value", "customer_acquisition_cost",
                    "per_capita_spend"}


def normalise_unit(value: float, unit: str, metric: str = "") -> tuple[float, str]:
    """Totals in money go to INR crore so they compare across sources.
    Per-share / per-order amounts stay in rupees (EPS of ₹5.20 is not 0.00000052 crore)."""
    if metric in PER_UNIT_METRICS and unit in TO_CRORE:
        return round(value * TO_CRORE[unit] * 1e7, 4), "INR"
    if unit in TO_CRORE:
        return round(value * TO_CRORE[unit], 6), "INR crore"
    return value, unit


def metric_key(fact: dict) -> str:
    if fact["metric"] != "other":
        return fact["metric"]
    slug = re.sub(r"[^a-z0-9]+", "_", fact.get("metric_label", "").lower()).strip("_")
    return f"other:{slug[:60] or 'unlabelled'}"


def store_fact(conn, doc_id: int, page: int, f: dict, verified: str, company: str, model: str,
               kind: str, stats: dict | None = None, subject_type: str | None = None) -> None:
    """Clean one verified model answer (pipeline/extract/normalise.py) and store it.
    raw keeps the model's original answer, so the cleaning can be re-run later."""
    from .industry import subject_type_for
    from .normalise import finalise_fact
    out = finalise_fact(f)
    subject = (f.get("subject") or "").strip() or company
    stype = subject_type or subject_type_for(subject, company)
    if stype == "company":
        subject = company
    check = "; ".join([verified, *out["notes"]])
    upsert_fact(conn, document_id=doc_id, entity=subject, metric=out["metric"], value=out["value"],
                unit=out["unit"], period=out["period"], period_type=out["period_type"],
                method=f"llm:{model}", page=str(page), raw={**f, "check": check, "pass": kind},
                subject_type=stype)
    if stats is not None:
        stats["kept"] += 1
        if any(n.startswith("relabelled") for n in out["notes"]):
            stats["relabelled"] = stats.get("relabelled", 0) + 1


# ----------------------------------------------------------------- main

def _find_overview_page(pages: list[str]) -> int:
    for i, t in enumerate(pages[:80]):
        low = t.lower()
        if "summary of our business" in low or ("overview" in low and "we are" in low):
            return i + 1
    return 1


def classify_document(conn, doc_id: int, llm: LocalLLM, pages: list[str] | None = None,
                      log=print) -> str:
    """One quick model call on the business overview page. Sets documents.sector/summary."""
    doc = conn.execute("SELECT company, local_path FROM documents WHERE id=?", (doc_id,)).fetchone()
    pages = pages if pages is not None else load_pages(doc["local_path"])
    limit = int(load_settings()["extract"]["max_chars_per_page"])
    ov = _find_overview_page(pages)
    log(f"  sector: reading overview page {ov} ...")
    sec = llm.json_chat(
        "You classify Indian companies for venture investors. First ask: who pays this company "
        "most of its revenue? If it is mainly businesses or governments, it is NOT a consumer "
        "company, even if its products end up with consumers.\n"
        "fintech = payments, lending, insurance, wealth, broking.\n"
        "d2c = brands selling mainly direct to consumers online or via own channels.\n"
        "consumer_brand = other branded consumer products sold to the public (via retailers, "
        "distributors, marketplaces).\n"
        "consumer_services = restaurants, travel, hospitality, education, entertainment, other "
        "services paid for by individuals.\n"
        "b2b_manufacturing = contract manufacturers, component makers, textiles/fabric mills, "
        "chemicals, defence, engineering, any maker selling to other companies.\n"
        "b2b_services = IT services, logistics, staffing, consulting, services sold to companies "
        "or governments.\n"
        "energy_infrastructure = power, renewables, mining, coal, oil and gas, construction, "
        "roads, utilities.\n"
        "other = anything else.",
        f"Company: {doc['company']}\n\nPage {ov}:\n{pages[ov - 1][:limit]}", SECTOR_SCHEMA)
    conn.execute("UPDATE documents SET sector=?, summary=? WHERE id=?",
                 (sec["sector"], sec["business_summary"], doc_id))
    conn.commit()
    return sec["sector"]


def extract_document(conn, doc_id: int, llm: LocalLLM | None = None, log=print,
                     fresh: bool = False) -> dict:
    from .industry import extract_industry, subject_type_for   # industry.py imports this module
    cfg = load_settings()["extract"]
    doc = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    if doc is None or not doc["local_path"]:
        raise ValueError(f"Document {doc_id} is not downloaded yet")
    llm = llm or LocalLLM()
    llm.check()
    if fresh:  # drop earlier model output for this document before re-extracting
        n = conn.execute("DELETE FROM facts WHERE document_id=? AND method LIKE 'llm:%'",
                         (doc_id,)).rowcount
        conn.execute("DELETE FROM claims WHERE document_id=?", (doc_id,))
        conn.commit()
        log(f"  cleared {n} earlier facts")
    company = doc["company"] or "the company"
    pages = load_pages(doc["local_path"])
    chosen = select_pages(pages, int(cfg["max_pages"]))
    limit = int(cfg["max_chars_per_page"])
    stats = {"doc_id": doc_id, "company": company, "model": llm.model, "pages_total": len(pages),
             "pages_read": chosen, "kept": 0, "rejected": 0, "reject_reasons": {}, "seconds": 0}
    t0 = time.monotonic()

    # 1. What does the company do? (sets the real sector, replacing the keyword hint)
    stats["sector"] = classify_document(conn, doc_id, llm, pages=pages, log=log)

    # 2. Metrics, page by page.
    for n, pg in enumerate(chosen, 1):
        text = pages[pg - 1][:limit]
        log(f"  page {pg} ({n}/{len(chosen)}) ...")
        try:
            out = llm.json_chat(SYSTEM.replace("{company}", company),
                                f"Company: {company}\n\nPage {pg}:\n{text}", FACTS_SCHEMA)
        except Exception as e:
            stats["reject_reasons"][f"page {pg} failed"] = str(e)[:200]
            continue
        page_nums = numbers_on_page(pages[pg - 1])
        for f in out.get("facts", []):
            keep, reason = verify_fact(f, pages[pg - 1], page_nums)
            if not keep:
                stats["rejected"] += 1
                stats["reject_reasons"][reason] = stats["reject_reasons"].get(reason, 0) + 1
                note_reject(stats, pg, reason, f)
                continue
            store_fact(conn, doc_id, pg, f, reason, company, llm.model, "kpi", stats)
        conn.commit()

    # 3. The industry side: business model, market, consumers, competitors.
    # A failure here keeps the company metrics above; the error is recorded.
    try:
        stats["industry"] = extract_industry(conn, doc_id, llm, log=log, pages=pages)
    except Exception as e:
        stats["industry"] = {"error": f"{type(e).__name__}: {str(e)[:300]}"}

    stats["seconds"] = round(time.monotonic() - t0)
    doc = conn.execute("SELECT meta FROM documents WHERE id=?", (doc_id,)).fetchone()   # industry pass wrote to it
    meta = (json.loads(doc["meta"] or "{}") or {})
    meta["extraction"] = {**stats, "at": now()}
    conn.execute("UPDATE documents SET status='extracted', meta=? WHERE id=?",
                 (json.dumps(meta, ensure_ascii=False), doc_id))
    conn.commit()
    return stats
