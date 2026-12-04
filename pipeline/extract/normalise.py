"""Turn a checked model answer into a clean fact: metric name, unit, value and period.

Problems seen on the first real filings (Razorpay, Hindustan Coca-Cola, Carlsberg):
- per-unit money ("realisation per case ₹ 312") converted to crore and shown as 0.00
- counts printed "in millions" (merchants, transactions) stored as INR crore
- volumes stored as percent ("818.20 %") because the model took the unit from a nearby column
- labels carrying footnotes and units ("EBITDA margin 5", "EBITDA (Rs million)"), so the
  same metric got several names and could not be compared

The fact's number is never changed by these rules; only its name and unit. The original
model answer is kept in facts.raw, so this can be re-run on stored facts at any time
(`python -m pipeline.run renormalise`).
"""
from __future__ import annotations

import re

from ..periods import parse_filing_period
from .drhp_facts import METRIC_WORDS, PER_UNIT_METRICS, TO_CRORE, check_label

# A cleaned label that means exactly one of our standard metrics.
SYNONYMS = {
    "revenue_from_operations": "revenue_from_operations",
    "revenue_from_operations_net": "revenue_from_operations",
    "ebitda": "ebitda", "adjusted_ebitda": "ebitda",
    "ebitda_margin": "ebitda_margin", "adjusted_ebitda_margin": "ebitda_margin",
    "pat": "pat", "profit_after_tax": "pat", "profit_after_tax_pat": "pat",
    "restated_profit_after_tax": "pat", "profit_for_the_year": "pat", "profit_for_the_period": "pat",
    "pat_margin": "pat_margin", "profit_after_tax_margin": "pat_margin",
    "gross_margin": "gross_margin",
    "roce": "roce", "return_on_capital_employed": "roce",
    "roe": "roe", "return_on_equity": "roe",
    "return_on_net_worth": "return_on_net_worth", "ronw": "return_on_net_worth",
    "eps": "eps", "basic_eps": "eps", "earnings_per_share": "eps", "basic_earnings_per_share": "eps",
    "gmv": "gmv", "gross_merchandise_value": "gmv",
    "tpv": "tpv", "total_payment_value": "tpv", "platform_tpv": "tpv",
    "aov": "average_order_value", "average_order_value": "average_order_value",
    "aum": "aum", "assets_under_management": "aum",
    "gnpa": "gnpa", "gross_npa": "gnpa", "nnpa": "nnpa", "net_npa": "nnpa",
    "take_rate": "take_rate", "contribution_margin": "contribution_margin",
}

# Words in a label that are units, currency or footnotes, not part of the metric's name.
_NOISE = {"rs", "inr", "million", "mn", "crore", "crores", "cr", "lakh", "lakhs", "billion", "bn",
          "in", "percent", "pct", "x", "times", "no", "nos", "restated", "consolidated", "standalone"}

_COUNT_WORDS = re.compile(r"\b(number of|no\. of|count|merchants?|customers?|users?|transactions?|"
                          r"stores?|outlets?|restaurants?|devices?|instruments?|employees?|"
                          r"orders?|cases?|volume|hectolit|units?|subscribers?|accounts?|pin ?codes?)\b")
_MONEY_WORDS = re.compile(r"\b(value|revenue|tpv|gmv|amount|spend|income|profit|cost|price|"
                          r"realisation|realization|sales|ebitda|expense|cash|aum|book|disburs)\b")
_PERCENT_OK = re.compile(r"(growth|cagr|change|increase|decrease|grew|return|roce|roe|ronw|y-?o-?y|"
                         r"coverage|conversion|utili[sz]ation)")
_PER_UNIT = re.compile(r"\bper\b|/\s*(case|hl|order|share|unit|customer|user|month|cover)")

COUNT_UNITS = {"INR crore": "crore (count)", "INR million": "million (count)", "INR lakh": "lakh (count)",
               "INR billion": "billion (count)", "INR": "count"}


def clean_slug(label: str) -> str:
    words = re.sub(r"[^a-z0-9]+", " ", (label or "").lower()).split()
    words = [w for w in words if w not in _NOISE]
    while words and re.fullmatch(r"\d{1,2}", words[-1]):     # footnote markers: "EBITDA margin 5"
        words.pop()
    return "_".join(words)[:60]


def finalise_fact(fact: dict) -> dict:
    """Return {metric, value, unit, period, period_type, notes} for one checked fact."""
    notes: list[str] = []
    f, note = check_label(fact)
    if note:
        notes.append(note)
    label = f.get("metric_label", "") or ""
    low = label.lower()
    slug = clean_slug(label)
    metric = f["metric"]

    # 1. An 'other' whose printed label plainly names a standard metric gets that name,
    #    if the unit fits (check_label again).
    if metric == "other" and slug in SYNONYMS:
        g, bad = check_label({**f, "metric": SYNONYMS[slug]})
        if not bad:
            metric = SYNONYMS[slug]
            notes.append(f"label '{label}' read as {metric}")

    # 2. Units.
    value, unit = float(f["value"]), f.get("unit", "")
    per_unit = metric in PER_UNIT_METRICS or bool(_PER_UNIT.search(low))
    is_count = metric == "other" and bool(_COUNT_WORDS.search(low)) and not _MONEY_WORDS.search(low)
    if unit in TO_CRORE and is_count:
        unit = COUNT_UNITS[unit]
        notes.append("count, not money")
    elif unit in TO_CRORE and per_unit:
        value, unit = round(value * TO_CRORE[unit] * 1e7, 4), "INR"
    elif unit in TO_CRORE:
        value, unit = round(value * TO_CRORE[unit], 6), "INR crore"
    elif unit == "percent" and abs(value) > 100 and not _PERCENT_OK.search(low):
        unit = "unclear"
        notes.append("over 100 % for a level, so the unit is doubtful")

    # 3. Period.
    p = parse_filing_period(f.get("period", ""))
    period, ptype = p if p else ((f.get("period") or "").strip()[:60] or "unknown", "as_written")
    if not p:
        notes.append("period not understood")

    key = metric if metric != "other" else f"other:{slug or 'unlabelled'}"
    return {"metric": key, "value": value, "unit": unit, "period": period, "period_type": ptype,
            "notes": notes, "fact": f}
