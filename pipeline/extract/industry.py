"""The industry side of a DRHP: what the business is, its market, its consumers, its rivals.

Every DRHP has an "Industry Overview" chapter, usually a commissioned report from a research
firm (Frost & Sullivan, Redseer, CRISIL, Technopak ...). It holds market sizes and CAGRs,
how consumers in the category behave, and benchmarking tables comparing the company with
its competitors. This module reads it in four passes:

1. profile   - first pages of "Our Business": industry, business model, revenue streams
2. market    - market size, CAGR, segment shares, penetration         -> facts (market)
3. consumer  - written statements on behaviour, trends, drivers       -> claims
4. peers     - competitor benchmarking tables                         -> facts (peer)

Nothing the model says is trusted as is: numbers must be printed on the page, quotes must
be found on the page, and competitor names must appear in the filing.
"""
from __future__ import annotations

import json
import re
import time

from ..config import load_industries, load_settings
from ..db import now, upsert_claim, upsert_fact
from ..periods import parse_filing_period
from .drhp_facts import METRICS, UNITS, check_label, metric_key, normalise_unit, note_reject, \
    numbers_on_page, verify_fact, _norm_number
from .llm import LocalLLM
from .pdftext import find_section, load_pages, select_industry_pages

INDUSTRY_HEADING = "INDUSTRY OVERVIEW"
BUSINESS_HEADING = "OUR BUSINESS"
AFTER_INDUSTRY = [BUSINESS_HEADING, "KEY REGULATIONS", "HISTORY AND CERTAIN"]
AFTER_BUSINESS = ["KEY REGULATIONS", "HISTORY AND CERTAIN", "OUR MANAGEMENT"]

BUSINESS_MODELS = ["d2c_online", "marketplace_sales", "offline_retail_own_stores", "distributors_general_trade",
                   "modern_trade", "quick_commerce", "franchise", "subscription", "commission_take_rate",
                   "lending_interest_spread", "fee_based", "insurance_premium", "saas_software",
                   "advertising", "b2b", "dine_in_and_delivery", "other"]
CLAIM_KINDS = ["consumer_behaviour", "trend", "growth_driver", "challenge", "competition",
               "business_model", "regulation"]
MARKET_METRICS = ["market_size", "market_cagr", "market_share", "penetration", "segment_size",
                  "per_capita_spend", "other"]
MARKET_UNITS = UNITS + ["USD million", "USD billion"]


def _facts_schema(metrics: list[str], units: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {"facts": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "subject": {"type": "string"},
                "metric": {"type": "string", "enum": metrics},
                "metric_label": {"type": "string"},
                "value_as_written": {"type": "string"},
                "value": {"type": "number"},
                "unit": {"type": "string", "enum": units},
                "period": {"type": "string"},
                "quote": {"type": "string"},
            },
            "required": ["subject", "metric", "metric_label", "value_as_written", "value", "unit",
                         "period", "quote"],
        }}},
        "required": ["facts"],
    }


def profile_schema(industries: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "industry": {"type": "string", "enum": industries},
            "sub_segment": {"type": "string"},
            "business_models": {"type": "array", "items": {"type": "string", "enum": BUSINESS_MODELS}},
            "how_it_makes_money": {"type": "string"},
            "revenue_streams": {"type": "array", "items": {"type": "string"}},
            "sales_channels": {"type": "array", "items": {"type": "string"}},
            "target_customers": {"type": "string"},
            "competitors_named": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["industry", "sub_segment", "business_models", "how_it_makes_money",
                     "revenue_streams", "sales_channels", "target_customers", "competitors_named"],
    }


CLAIMS_SCHEMA = {
    "type": "object",
    "properties": {"claims": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": CLAIM_KINDS},
            "subject": {"type": "string"},
            "statement": {"type": "string"},
            "quote": {"type": "string"},
        },
        "required": ["kind", "subject", "statement", "quote"],
    }}},
    "required": ["claims"],
}

COMMON_RULES = """- Only use what is printed on THIS page. Never calculate, estimate or use outside knowledge.
- value_as_written: copy the number exactly as printed, e.g. "2,076.53" or "11.2%".
- value: the same number as a plain number. Numbers in brackets, e.g. (54), are negative.
- unit: from the table header or sentence ("INR billion", "USD million", "%" -> "percent").
- period: as printed, e.g. "FY2025", "FY2030F", "CY2025", "FY2025-FY2030F" for a CAGR.
- metric_label: the label exactly as printed.
- quote: the shortest phrase from the page containing the number and its label.
- Return at most 15 facts: the latest periods and the most important figures first."""

PROFILE_PROMPT = """You describe an Indian company's business for venture investors, using only \
the pages given (the opening of the "Our Business" section of its IPO filing).
- industry: pick the closest from the list.
- sub_segment: the specific niche in a few words, e.g. "premium Burmese casual dining".
- business_models: every model that applies.
- how_it_makes_money: two or three plain sentences.
- revenue_streams, sales_channels: short phrases, as described on the pages.
- competitors_named: only companies or brands the pages name as competitors or peers; else empty."""

MARKET_PROMPT = """You extract market data from one page of the industry report inside an Indian \
IPO filing. Rules:
""" + COMMON_RULES + """
- subject: the market or segment, with its geography, e.g. "India full-service dining market", \
"India organised food services". Never the company itself.
- metric: market_size (total value of a market), segment_size (value of one part of it), \
market_cagr (growth rate over a period), market_share (a share of a market, %), penetration \
(% of people or spend reached), per_capita_spend. If nothing fits exactly, use "other".
- Skip general economy figures (GDP, inflation, interest rates, population).
- If the page has no market data, return an empty list."""

PEER_PROMPT = """You extract a competitor benchmarking table from one page of the industry report \
inside an Indian IPO filing. Rules:
""" + COMMON_RULES + """
- subject: the company or brand name exactly as printed in its row.
- metric_label: the table's metric as printed (the heading may be in the context from the \
previous page), e.g. "Revenue from operations", "EBITDA margin", "Number of restaurants".
- metric: pick a list item ONLY if it means exactly the same thing as the label; else "other".
- One fact per company per year. "NA" or "-" cells are skipped.
- If the page has no comparison table, return an empty list."""

CONSUMER_PROMPT = """You pull out what an industry report says about consumers and the market, \
from one page of an Indian IPO filing, for a venture investor studying the category. Rules:
- kind: consumer_behaviour (how and why people buy, use, choose, pay or repeat), trend, \
growth_driver, challenge, competition, business_model, regulation.
- subject: who or what it is about, e.g. "Indian urban diners", "Tier 2 city consumers", \
"India food services market".
- statement: one plain sentence in your own words. Do not add any number that is not on the page.
- quote: copy the sentence from the page that supports it, word for word.
- Prefer specific, surprising or decision-useful points over generic ones. At most 8 claims.
- If the page has nothing about consumers or the market, return an empty list."""


# ----------------------------------------------------------------- verification

def _norm_text(s: str) -> str:
    s = re.sub(r"-\s*\n\s*", "", s)                  # words split across lines
    s = s.replace("’", "'").replace("“", '"').replace("”", '"')
    return " ".join(re.findall(r"[a-z0-9%.']+", s.lower()))


def verify_claim(claim: dict, page_text: str, page_numbers: set[str]) -> tuple[bool, str]:
    """A statement is kept only if its quote is on the page and it adds no new numbers."""
    quote = _norm_text(claim.get("quote", ""))
    if len(quote.split()) < 5:
        return False, "quote too short"
    page = _norm_text(page_text)
    if quote in page:
        result = "quote verified"
    else:
        words = [w for w in quote.split() if len(w) >= 3]
        page_words = set(page.split())
        if not words or sum(w in page_words for w in words) / len(words) < 0.9:
            return False, "quote not on page"
        result = "quote verified (approximate)"
    for raw in re.findall(r"\d[\d,]*(?:\.\d+)?", claim.get("statement", "")):
        n = _norm_number(raw)
        if n and n not in page_numbers:
            return False, "statement has a number not on the page"
    return True, result


def name_in_text(name: str, text: str) -> bool:
    """Is this company name printed in the text? Ignores case, punctuation and 'Ltd'."""
    words = [w for w in _norm_text(name).split()
             if w not in ("ltd", "ltd.", "limited", "pvt", "pvt.", "private", "the", "india", "inc")]
    if not words:
        return False
    # The whole name (up to 4 words) must appear in sequence: two words alone, e.g.
    # "made up", are too easily found somewhere in a 400-page filing.
    return f" {' '.join(words[:4])} " in f" {_norm_text(text)} "


def subject_type_for(subject: str, company: str) -> str:
    s = subject.lower()
    if s in ("the company", "issuer", "we", company.lower()) or name_in_text(subject, company):
        return "company"
    if re.search(r"\b(market|industry|segment|sector)\b", s) and \
            not re.search(r"\b(ltd|limited|pvt|private)\b", s):
        return "market"
    return "peer"


# ----------------------------------------------------------------- passes

def _period(text: str) -> tuple[str, str]:
    p = parse_filing_period(text)
    return p if p else ((text or "").strip()[:60] or "unknown", "as_written")


def _store_facts(conn, doc_id, page_no, facts, page_text, company, llm, stats, kind, with_context=""):
    nums = numbers_on_page(page_text)
    for f in facts:
        keep, reason = verify_fact(f, page_text, nums)
        if keep and kind == "peer" and not name_in_text(f["subject"], page_text + with_context):
            keep, reason = False, "company name not on page"
        if not keep:
            stats["rejected"] += 1
            stats["reject_reasons"][reason] = stats["reject_reasons"].get(reason, 0) + 1
            note_reject(stats, page_no, reason, f)
            continue
        f, note = check_label(f)
        if note:
            stats["relabelled"] += 1
            reason = f"{reason}; {note}"
        period, ptype = _period(f["period"])
        value, unit = normalise_unit(float(f["value"]), f["unit"], f["metric"])
        subject = f["subject"].strip() or company
        stype = "market" if kind == "market" else subject_type_for(subject, company)
        if stype == "company":
            subject = company
        upsert_fact(conn, document_id=doc_id, entity=subject, metric=metric_key(f), value=value,
                    unit=unit, period=period, period_type=ptype, method=f"llm:{llm.model}",
                    page=str(page_no), raw={**f, "check": reason, "pass": kind}, subject_type=stype)
        stats["kept"] += 1


def build_profile(conn, doc_id, pages, llm, company, cfg, log=print) -> dict | None:
    industries = load_industries()
    biz = find_section(pages, BUSINESS_HEADING, AFTER_BUSINESS)
    if biz:
        chosen = list(range(biz[0], min(biz[1], biz[0] + int(cfg["profile_pages"]) - 1) + 1))
    else:
        chosen = [next((i + 1 for i, t in enumerate(pages[:80]) if "summary of our business" in t.lower()), 1)]
    log(f"  profile: pages {chosen} ...")
    text = "\n\n".join(f"Page {pg}:\n{pages[pg - 1][:5000]}" for pg in chosen)
    choices = "\n".join(f"- {k}: {v['name']}" for k, v in industries.items())
    prof = llm.json_chat(PROFILE_PROMPT, f"Company: {company}\n\nIndustries:\n{choices}\n\n{text}",
                         profile_schema(list(industries)))
    # Competitors the model names must actually be named somewhere in the filing.
    full = "\n".join(pages)
    named = prof.get("competitors_named", [])
    prof["competitors_named"] = [c for c in named if name_in_text(c, full)]
    prof["competitors_dropped"] = [c for c in named if c not in prof["competitors_named"]]
    prof["pages"] = chosen
    conn.execute("UPDATE documents SET industry=?, profile=? WHERE id=?",
                 (prof["industry"], json.dumps(prof, ensure_ascii=False), doc_id))
    conn.commit()
    return prof


def extract_industry(conn, doc_id: int, llm: LocalLLM, log=print, pages: list[str] | None = None) -> dict:
    cfg = load_settings()["industry"]
    limit = int(load_settings()["extract"]["max_chars_per_page"])
    doc = conn.execute("SELECT company, local_path FROM documents WHERE id=?", (doc_id,)).fetchone()
    company = doc["company"] or "the company"
    pages = pages if pages is not None else load_pages(doc["local_path"])
    stats = {"kept": 0, "relabelled": 0, "rejected": 0, "claims_kept": 0, "claims_rejected": 0,
             "reject_reasons": {}, "pages": {}, "seconds": 0}
    t0 = time.monotonic()

    prof = build_profile(conn, doc_id, pages, llm, company, cfg, log)
    stats["industry"] = prof["industry"] if prof else None

    sec = find_section(pages, INDUSTRY_HEADING, AFTER_INDUSTRY)
    if not sec:
        stats["note"] = "no Industry Overview section found"
        stats["seconds"] = round(time.monotonic() - t0)
        _stamp(conn, doc_id, stats)
        return stats
    stats["section"] = list(sec)
    chosen = select_industry_pages(pages, *sec, {"market": int(cfg["market_pages"]),
                                                 "consumer": int(cfg["consumer_pages"]),
                                                 "peer": int(cfg["peer_pages"])})
    stats["pages"] = chosen

    for kind, page_list in chosen.items():
        for pg in page_list:
            text = pages[pg - 1]
            log(f"  {kind}: page {pg} ...")
            try:
                if kind == "consumer":
                    out = llm.json_chat(CONSUMER_PROMPT, f"Page {pg}:\n{text[:limit]}", CLAIMS_SCHEMA)
                    nums = numbers_on_page(text)
                    for c in out.get("claims", []):
                        keep, reason = verify_claim(c, text, nums)
                        if not keep:
                            stats["claims_rejected"] += 1
                            stats["reject_reasons"][reason] = stats["reject_reasons"].get(reason, 0) + 1
                            continue
                        upsert_claim(conn, document_id=doc_id, industry=stats["industry"],
                                     subject=c["subject"].strip(), kind=c["kind"],
                                     statement=c["statement"].strip(), quote=c["quote"].strip(),
                                     page=str(pg), method=f"llm:{llm.model}", check_result=reason)
                        stats["claims_kept"] += 1
                elif kind == "market":
                    out = llm.json_chat(MARKET_PROMPT, f"Page {pg}:\n{text[:limit]}",
                                        _facts_schema(MARKET_METRICS, MARKET_UNITS))
                    _store_facts(conn, doc_id, pg, out.get("facts", []), text, company, llm, stats, "market")
                else:   # peer tables often continue from the previous page: give its end as context
                    ctx = pages[pg - 2][-800:] if pg >= 2 else ""
                    out = llm.json_chat(PEER_PROMPT.replace("{company}", company),
                                        f"Company filing: {company}\n\nEnd of previous page (context "
                                        f"only, do not extract from it):\n{ctx}\n\nPage {pg}:\n{text[:limit]}",
                                        _facts_schema(METRICS, MARKET_UNITS))
                    _store_facts(conn, doc_id, pg, out.get("facts", []), text, company, llm, stats, "peer",
                                 with_context=ctx)
            except Exception as e:
                stats["reject_reasons"][f"page {pg} failed"] = str(e)[:200]
            conn.commit()

    stats["seconds"] = round(time.monotonic() - t0)
    _stamp(conn, doc_id, stats)
    return stats


def _stamp(conn, doc_id: int, stats: dict) -> None:
    """Record the run in documents.meta; the database merge uses 'at' to pick the newer copy."""
    row = conn.execute("SELECT meta FROM documents WHERE id=?", (doc_id,)).fetchone()
    meta = (json.loads(row["meta"] or "{}") or {})
    meta["industry_extraction"] = {**stats, "at": now()}
    conn.execute("UPDATE documents SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), doc_id))
    conn.commit()
