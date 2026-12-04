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
