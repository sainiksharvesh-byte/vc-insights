"""Deal terms read from a headline by fixed rules: amount, currency, round, valuation and investors.

Only what the headline states is taken. Amounts are kept as stated (₹ crore, $ million); totals across
deals convert at a fixed ₹85 per US$ and are labelled approximate on the site.

  parse("Sneaker brand Zaydn raises $681K in seed round led by IPV")
  -> {"amount": 0.681, "currency": "USD", "usd_m": 0.681, "inr_cr": 5.79, "round": "Seed", "investors": ["IPV"], ...}
"""
from __future__ import annotations

import re

INR_PER_USD = 85.0

_NUM = r"(\d[\d,]*(?:\.\d+)?)"
INR = re.compile(r"(?:Rs\.?|₹|INR)\s*" + _NUM + r"[\s-]*(lakh[\s-]*crores?|crores?|cr|lakhs?|lacs?|lkh|bn|billion|mn|million|k)?\b", re.I)
USD = re.compile(r"(?:US\$|\$|USD)\s*" + _NUM + r"[\s-]*(million|mn|mln|m|billion|bn|b|k|thousand)?\b", re.I)
VALUATION_AFTER = re.compile(r"^\W{0,3}(\w+\W+){0,2}valuation", re.I)
VALUATION_BEFORE = re.compile(r"(valuation|valued|valuing)\W+(\w+\W+){0,2}$", re.I)
ROUND = re.compile(r"\b(pre[- ]seed|seed|angel|pre[- ]series[- ]?[a-f]|series[- ]?[a-h]\d?|bridge|venture debt|debt|"
                   r"pre[- ]ipo|growth|strategic)\b(?:\s+(?:round|funding|financing))?", re.I)
INVESTOR = re.compile(r"\b(?:led by|co-led by|from|backed by|with participation from|participation from|by)\s+(?:[a-z][a-z-]*\s+){0,3}"
                      r"((?:[A-Z][\w&.'’-]*|of|and|&)(?:\s+(?:[A-Z][\w&.'’-]*|of|and|&|Ventures|Capital|Partners)){0,6})")
STOP_TAIL = re.compile(r"\s+(?:and|&|of|To|For|In|At|As|On|With|The|Others?)$")
NOT_INVESTOR = {"Existing", "Investors", "Others", "Its", "The", "Series", "Rs", "INR", "USD", "Seed", "Angel", "Pre",
                "Funding", "Round", "Shark", "India", "Indian"}


def _scale_inr(v: float, unit: str) -> float:
    """₹ crore."""
    u = (unit or "").lower()
    if u.startswith("lakh") and "cr" in u:
        return v * 1e5
    if u.startswith(("cr", "crore")):
        return v
    if u.startswith(("lakh", "lac", "lkh")):
        return v / 100
    if u in ("bn", "billion"):
        return v * 100
    if u in ("mn", "million"):
        return v / 10
    if u == "k":
        return v / 1e4
    return v / 1e7                       # plain rupees


def _scale_usd(v: float, unit: str) -> float:
    """US$ million."""
    u = (unit or "").lower()
    if u in ("billion", "bn", "b"):
        return v * 1000
    if u in ("k", "thousand"):
        return v / 1000
    if u in ("million", "mn", "mln", "m"):
        return v
    return v / 1e6


def _amounts(title: str):
    """[(kind, inr_cr, usd_m, text)] for every money figure; kind is 'valuation' or 'amount'."""
    out = []
    for rx, cur in ((INR, "INR"), (USD, "USD")):
        for m in rx.finditer(title):
            v = float(m.group(1).replace(",", ""))
            if cur == "INR":
                inr = _scale_inr(v, m.group(2))
                usd = inr * 10 / INR_PER_USD
            else:
                usd = _scale_usd(v, m.group(2))
                inr = usd * INR_PER_USD / 10
            kind = "valuation" if (VALUATION_AFTER.search(title[m.end():]) or VALUATION_BEFORE.search(title[:m.start()])) else "amount"
            out.append((m.start(), kind, round(inr, 2), round(usd, 3), m.group(0).strip(), cur))
    return sorted(out)


def investors(title: str) -> list[str]:
    out = []
    for m in INVESTOR.finditer(title):
        chunk = m.group(1)
        for part in re.split(r",\s*|\s+and\s+|\s*&\s+(?=[A-Z])", chunk):
            for _ in range(3):
                part = STOP_TAIL.sub("", part.strip(" .,'’"))
            if part and part.split()[0] not in NOT_INVESTOR and len(part) > 1 and not part.isdigit():
                out.append(part)
    return list(dict.fromkeys(out))


def parse(title: str) -> dict:
    amts = _amounts(title)
    raise_ = next((a for a in amts if a[1] == "amount"), None)
    val = next((a for a in amts if a[1] == "valuation"), None)
    rnd = ROUND.search(title)
    r = {"round": "", "amount_text": "", "currency": "", "inr_cr": None, "usd_m": None, "valuation_usd_m": None,
         "investors": investors(title)}
    if rnd:
        word = re.sub(r"[- ]+", " ", rnd.group(1)).strip()
        r["round"] = word.title().replace("Ipo", "IPO").replace("Pre Ipo", "Pre-IPO").replace("Pre Seed", "Pre-seed") \
            .replace("Pre Series", "Pre-Series")
    if raise_:
        r.update(amount_text=raise_[4], currency=raise_[5], inr_cr=raise_[2], usd_m=raise_[3])
    if val:
        r["valuation_usd_m"] = val[3]
    return r


def money(usd_m: float | None) -> str:
    """Short display: $1.2B, $27M, $680K."""
    if usd_m is None:
        return ""
    if usd_m >= 1000:
        return f"${usd_m / 1000:.1f}B"
    if usd_m >= 1:
        return f"${usd_m:,.1f}M".replace(".0M", "M")
    return f"${usd_m * 1000:,.0f}K"
