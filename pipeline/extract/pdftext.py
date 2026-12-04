"""PDF -> per-page text, cached next to the PDF, plus page selection.

A DRHP runs 300-500 pages. A local model can read maybe 10 of them in reasonable
time, so we score every page for financial / KPI content and keep the best ones.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pymupdf

# Weighted terms. Strong signals (KPI tables) count more than general words.
PAGE_TERMS = {
    # financial KPI tables
    "key performance indicator": 8, "basis for offer price": 6, "operational metrics": 6,
    "revenue from operations": 2, "ebitda": 2, "ebitda margin": 3, "pat margin": 3,
    "gross margin": 3, "contribution margin": 4, "return on capital employed": 2,
    # consumer / D2C
    "average order value": 5, "repeat": 2, "customer acquisition": 5, "gmv": 4,
    "gross merchandise value": 5, "same store": 4, "same-store": 4, "d2c": 3,
    "direct-to-consumer": 3, "quick commerce": 3, "marketplace": 1, "omnichannel": 2,
    "number of customers": 4, "active customers": 4, "outlets": 1, "stores": 1,
    # fintech
    "assets under management": 4, "aum": 3, "disbursement": 3, "loan book": 4,
    "gnpa": 4, "nnpa": 4, "total payment value": 5, "tpv": 4, "take rate": 5,
    "merchants": 2, "transactions": 1, "net interest margin": 4,
    # market
    "market size": 4, "cagr": 3, "industry overview": 3,
}

# Pages made mostly of boilerplate rarely contain metrics.
NEGATIVE_TERMS = {"risk factors": -2, "outstanding litigation": -6, "material contracts": -6,
                  "definitions and abbreviations": -6, "glossary": -4, "articles of association": -8}


def pages_cache_path(pdf_path: str | Path) -> Path:
    return Path(pdf_path).with_suffix(".pages.json")


def load_pages(pdf_path: str | Path) -> list[str]:
    """Return text of each page (index 0 = page 1). Cached after the first read."""
    cache = pages_cache_path(pdf_path)
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    with pymupdf.open(pdf_path) as doc:
        pages = [p.get_text() for p in doc]
    cache.write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
    return pages


def score_page(text: str) -> float:
    t = text.lower()
    s = sum(w * t.count(k) for k, w in PAGE_TERMS.items())
    s += sum(w for k, w in NEGATIVE_TERMS.items() if k in t)
    # Tables full of numbers are where metrics live.
    numbers = len(re.findall(r"\d[\d,]*\.\d+|\d{1,3}(?:,\d{2,3})+", text))
    return s + min(numbers, 80) * 0.15


def select_pages(pages: list[str], max_pages: int) -> list[int]:
    """Return 1-based page numbers of the most metric-dense pages, in page order."""
    scored = sorted(((score_page(t), i + 1) for i, t in enumerate(pages) if t.strip()), reverse=True)
    return sorted(pg for s, pg in scored[:max_pages] if s > 0)


# ----------------------------------------------------------------- sections

def _is_heading_page(text: str, heading: str) -> bool:
    """True if a section heading opens this page (not a table-of-contents line)."""
    head = " ".join(text[:400].split())
    i = head.find(heading)                 # headings are printed in capitals
    return i != -1 and i < 120 and "...." not in head[i:i + len(heading) + 20]


def find_section(pages: list[str], heading: str, next_headings: list[str],
                 skip: int = 10, max_len: int = 160) -> tuple[int, int] | None:
    """1-based (first, last) page of a DRHP section such as 'INDUSTRY OVERVIEW'.

    Starts at the first page (after the contents pages) that opens with the heading and
    ends before the next section's opening page."""
    start = next((i for i in range(skip, len(pages)) if _is_heading_page(pages[i], heading)), None)
    if start is None:
        return None
    for j in range(start + 1, min(len(pages), start + max_len)):
        if any(_is_heading_page(pages[j], h) for h in next_headings):
            return start + 1, j
    return start + 1, min(len(pages), start + max_len)


# Kinds of industry-chapter page. Each page goes to the kind it scores highest on.
INDUSTRY_TERMS = {
    "market": {"cagr": 4, "market size": 5, "market": 1, "penetration": 3, "organised": 2,
               "unorganised": 2, "segment": 1, "billion": 1, "share of": 2, "forecast": 1},
    "consumer": {"consumer": 2, "prefer": 3, "behaviour": 5, "behavior": 5, "trend": 2, "driver": 2,
                 "frequency": 3, "occasion": 3, "millennial": 3, "gen z": 3, "tier 2": 2, "tier-2": 2,
                 "discretionary": 2, "loyal": 3, "convenience": 2, "aspiration": 3, "premium": 1,
                 "habit": 3, "awareness": 2, "trust": 2, "spend": 1},
    "peer": {"benchmark": 6, "peer": 4, "ltd.": 2, "limited": 1, "competitive landscape": 6,
             "key players": 5, "company profile": 3},
}
# Macro-economy filler at the start of most industry chapters (GDP, inflation, rates).
MACRO_TERMS = {"gdp": 3, "inflation": 3, "imf": 3, "repo rate": 4, "fiscal deficit": 4,
               "current account": 4, "monetary policy": 4, "foreign exchange reserve": 4}


def classify_industry_page(text: str) -> tuple[str, float]:
    """Return (kind, score) for one industry-chapter page. kind 'macro' pages are skipped."""
    t = text.lower()
    numbers = len(re.findall(r"\d[\d,]*\.\d+|\(\d[\d,.]*\)|\d+(?:\.\d+)?%", text))
    scores = {k: sum(w * t.count(term) for term, w in terms.items()) for k, terms in INDUSTRY_TERMS.items()}
    scores["market"] += min(numbers, 40) * 0.1
    scores["peer"] += min(numbers, 120) * 0.05 if scores["peer"] > 0 else 0
    scores["consumer"] += min(len(t) / 1000, 4)          # statements live in prose-heavy pages
    macro = sum(w * t.count(term) for term, w in MACRO_TERMS.items())
    kind = max(scores, key=scores.get)
    if macro > scores[kind]:
        return "macro", macro
    return kind, scores[kind]


def select_industry_pages(pages: list[str], first: int, last: int,
                          per_kind: dict[str, int]) -> dict[str, list[int]]:
    """Best pages of each kind inside the industry chapter, 1-based, each page used once."""
    by_kind: dict[str, list[tuple[float, int]]] = {}
    for pg in range(first, last + 1):
        text = pages[pg - 1]
        if len(text.strip()) < 200:
            continue
        kind, score = classify_industry_page(text)
        if kind != "macro" and score > 0:
            by_kind.setdefault(kind, []).append((score, pg))
    out = {}
    for kind, n in per_kind.items():
        best = sorted(by_kind.get(kind, []), reverse=True)[:n]
        out[kind] = sorted(pg for _, pg in best)
    return out
