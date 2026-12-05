"""Company financials read from results headlines by fixed rules.

Indian startup and business outlets (Entrackr, Inc42, Moneycontrol, ET and others) report the annual
filings of private companies in headlines such as
  "Zepto doubles revenue in FY26, losses widen to Rs 5,905 Cr"
  "Dhan parent posts Rs 905 Cr revenue and Rs 326 Cr profits in FY26"
  "Zetwerk's revenue rebounds 24% to Rs 15,900 Cr in FY26"
Only what the headline states is taken: the company (the headline's subject), the fiscal year, and
each figure with the metric it belongs to (revenue, profit, loss, EBITDA, GMV, ARR) and any growth
rate. Figures are kept in ₹ crore; US$ figures convert at the fixed rate in deals.py.

  parse("Zepto doubles revenue in FY26, losses widen to Rs 5,905 Cr")
  -> {"company": "Zepto", "fy": "FY26", "figures": [{"metric": "revenue", "growth": 100.0, ...},
                                                    {"metric": "loss", "inr_cr": 5905.0, "direction": "widen", ...}]}
"""
from __future__ import annotations

import re

from .deals import _amounts

METRICS = [
    ("revenue", r"operating revenue|revenue from operations|revenues?|top[- ]?line|turnover|net sales|sales|income from operations"),
    ("ebitda", r"EBITDA"),
    ("gmv", r"GMV|gross merchandise value"),
    ("arr", r"ARR|annual(?:ised|ized)? run[- ]rate|run[- ]rate"),
    ("loss", r"net loss|losses|loss|in the red|burn"),
    ("profit", r"net profit|profits?|PAT|profitable|in the black|turns? profitable"),
]
METRIC_RX = re.compile(r"\b(" + "|".join(f"(?P<{k}>{v})" for k, v in METRICS) + r")\b", re.I)
FY_RX = re.compile(r"\bFY\s?'?(\d{4}|\d{2})\b|\b20(\d\d)\s?[-–/]\s?(\d\d)\b")
UP = r"up|rises?|rose|grows?|grew|jumps?|surges?|soars?|climbs?|increases?|rebounds?|zooms?|spikes?|swells?|grows by|rises by|jumps by"
DOWN = r"down|falls?|fell|drops?|declines?|dips?|slumps?|plunges?|shrinks?|slides?|contracts?|decreases?|tumbles?"
GROWTH_RX = re.compile(rf"\b(?:(?P<up>{UP})|(?P<down>{DOWN}))\s+(?:by\s+|nearly\s+|over\s+|about\s+|~)?(?P<pct>\d+(?:\.\d+)?)\s?%", re.I)
PCT_FIRST = re.compile(rf"(?P<pct>\d+(?:\.\d+)?)\s?%\s+(?:(?P<up>jump|rise|growth|surge|increase|spike|YoY growth)|(?P<down>fall|drop|decline|dip|slump))", re.I)
MULT_RX = re.compile(r"\b(?P<w>doubles?|doubled|triples?|tripled|quadruples?)\b|\b(?:grows?|jumps?|surges?|rises?)\s+(?P<x>\d+(?:\.\d+)?)\s?[xX]\b", re.I)
DIRECTION_RX = re.compile(r"\b(narrows?|narrowed|widens?|widened|shrinks?|halves|halved|deepens?|trims?|cuts?)\b", re.I)
SCALE_BRAND = re.compile(r"(?:Rs\.?|₹|INR)\s*(\d[\d,]*(?:\.\d+)?)[\s-]*(crore|cr)[\s-]+(?:\w+\s+){0,2}(brand|company|business|empire|startup|D2C brand)\b", re.I)

SUBJECT_STOP = re.compile(
    r"(?:’s|'s)\b|\s(?:posts?|reports?|clocks?|records?|crosses?|logs?|turns?|narrows?|widens?|doubles?|triples?|grows?|"
    r"rises?|jumps?|surges?|soars?|climbs?|falls?|declines?|drops?|registers?|achieves?|hits?|nears?|sees?|scales?|becomes?|"
    r"books?|bags?|reaches?|touches?|zooms?|rebounds?|slips?|dips?|cuts?|trims?|halves|swings?|stays?|remains?|continues?|"
    r"files?|shows?|delivers?|generates?|earns?|makes?|nets?|reported|posted|clocked|recorded|crossed|"
    r"results|earnings|shares?|stock|looks?|says?|announces?|declares?|beats?|misses?|Q[1-4]|H[12]|"
    r"FY\s?\d{2}|revenue|revenues|loss|losses|profit|profits|sales|topline|turnover|ebitda|gmv|arr)\b", re.I)
LEAD = re.compile(r"^(?:exclusive|report|breaking|data|explained|analysis|fy\d\d(?: results)?)\s*[:|-]\s*", re.I)
CONNECT = {"of", "and", "&", "the", "de", "for", "by", "on", "in"}
NOT_COMPANY = {"india", "indian", "startups", "startup", "report", "govt", "government", "fmcg", "q-commerce",
               "quick commerce", "d2c", "edtech", "fintech", "industry", "sector", "market", "companies", "brands",
               "unicorns", "listed", "top", "these", "how", "why", "what", "here"}


FORWARD = re.compile(r"\b(targets?|aims?|eyes|plans?|expects?|projects?|forecasts?|guidance|to reach|to cross|to touch|by 20\d\d|"
                     r"by FY\s?\d\d|in next|could|can|may|might|will|set to|on track to|hopes?|wants?)\b|\?", re.I)
QUARTER = re.compile(r"\b(Q[1-4]|H[12]|9M)\b|\b(quarter|quarterly|half[- ]year|nine months|Apr(?:il)?\s?-\s?Sep\w*|Oct\w*\s?-\s?Dec\w*|Jan\w*\s?-\s?Mar\w*|Jul\w*\s?-\s?Sep\w*)\b", re.I)


QUALIFIER = {"consolidated", "standalone", "net", "operating", "total", "annual", "gross", "overall"}


def _company(title: str) -> tuple[str, bool]:
    """(company name, is a parent/group entity) from the headline's subject, or ("", False)."""
    t = LEAD.sub("", title.strip())
    m = SUBJECT_STOP.search(t)
    if not m or m.start() == 0:
        return "", False
    if m.group(0) in ("’s", "'s"):
        # "Kusha Kapila's Underneat Clocks ..." : a capitalised name right after the possessive is the company
        after = re.match(r"\s+((?:[A-Z][\w&.-]*\s+){1,4}?)(?=" + SUBJECT_STOP.pattern[SUBJECT_STOP.pattern.index("(?:posts"):] + ")",
                         t[m.end():], re.I)
        if after and not METRIC_RX.match(after.group(1).strip()) and not FY_RX.match(after.group(1).strip()):
            name = after.group(1).strip()
            if name.split()[0].lower() not in QUALIFIER:
                return name, False
    subj = t[:m.start()].strip(" ,:-‘’'\"“”")
    parent = False
    subj = re.sub(r"\s*\([^)]*\)", "", subj)                       # "TBX (formerly TransBnk)" -> "TBX"
    subj = re.sub(r"\s+(?:Q[1-4]|H[12])(?:\s?FY\s?\d{2})?$", "", subj)
    subj = re.split(r"\s+(?:parent|owner)\s+(?=[A-Z])", subj, flags=re.I)[-1]
    pm = re.search(r"\s+(?:parent|group|holding company|owner|operator)$", subj, re.I)
    if pm:
        subj, parent = subj[:pm.start()], True
    subj = re.split(r"[A-Za-z]+-(?:backed|owned|led|funded|based|focused)\s+", subj)[-1]
    words = subj.split()
    while words and words[-1].lower() in QUALIFIER:                  # "Razorpay consolidated" -> "Razorpay"
        words = words[:-1]
    # drop a lowercase descriptor in front: "Ice cream brand Hocco" -> "Hocco"
    last_lower = max((i for i, w in enumerate(words) if w.islower() and w not in CONNECT), default=-1)
    words = words[last_lower + 1:]
    while words and words[0].lower() in CONNECT:
        words = words[1:]
    name = " ".join(words).strip(" ,:-‘’'\"“”")
    if not name or not any(ch.isupper() or ch.isdigit() for ch in name.split()[0]) or len(words) > 6 or name.lower() in NOT_COMPANY:
        return "", False
    return name, parent


def _fy(title: str) -> str:
    m = FY_RX.search(title)
    if not m:
        return ""
    if m.group(1):
        y = m.group(1)[-2:]
    else:
        y = m.group(3)
    return f"FY{y}"


def _clauses(title: str) -> list[tuple[int, int]]:
    cuts = [0] + [m.end() for m in re.finditer(r",|;|\s(?:and|while|but|as|with|amid|even as)\s", title)] + [len(title)]
    return [(cuts[i], cuts[i + 1]) for i in range(len(cuts) - 1)]


def parse(title: str) -> dict | None:
    """None unless the headline reports at least one figure or growth rate for a named metric."""
    metrics = [(m.start(), next(k for k, _ in METRICS if m.group(k))) for m in METRIC_RX.finditer(title)]
    if not metrics and not SCALE_BRAND.search(title):
        return None
    if FORWARD.search(title):
        return None
    amounts = [a for a in _amounts(title) if a[1] == "amount"]
    figures = {}
    for lo, hi in _clauses(title):
        ms = [(p, k) for p, k in metrics if lo <= p < hi]
        if not ms:
            continue
        seg = title[lo:hi]
        for a in (a for a in amounts if lo <= a[0] < hi):
            p, k = min(ms, key=lambda x: (abs(x[0] - a[0]) + (0 if x[0] < a[0] else 3)))
            figures.setdefault(k, {"metric": k})
            figures[k].setdefault("inr_cr", a[2])
            figures[k].setdefault("text", a[4])
        g = GROWTH_RX.search(seg) or PCT_FIRST.search(seg)
        mult = MULT_RX.search(seg)
        k0 = ms[0][1]
        if g:
            pct = float(g.group("pct"))
            figures.setdefault(k0, {"metric": k0})["growth"] = pct if g.group("up") else -pct
        elif mult:
            w = (mult.group("w") or "").lower()
            x = 2 if w.startswith("doubl") else 3 if w.startswith("tripl") else 4 if w.startswith("quadrupl") else float(mult.group("x") or 1)
            figures.setdefault(k0, {"metric": k0})["growth"] = round((x - 1) * 100, 1)
        d = DIRECTION_RX.search(seg)
        if d and any(k in ("loss", "profit") for _, k in ms):
            k = next(k for _, k in ms if k in ("loss", "profit"))
            word = d.group(1).lower()
            figures.setdefault(k, {"metric": k})["direction"] = "narrowed" if word.startswith(("narrow", "shrink", "halv", "trim", "cut")) else "widened"
    if "profit" in figures and re.search(r"\bturns? profitable|in the black\b", title, re.I):
        figures["profit"]["direction"] = "turned profitable"
    sb = SCALE_BRAND.search(title)
    if sb and "revenue" not in figures:
        figures["revenue"] = {"metric": "revenue", "inr_cr": float(sb.group(1).replace(",", "")), "text": sb.group(0), "scale": True}
    figures = {k: f for k, f in figures.items() if len(f) > 1}
    if not figures:
        return None
    company, parent = _company(title)
    q = QUARTER.search(title)
    return {"company": company, "parent": parent, "fy": _fy(title), "quarter": (q.group(0).upper() if q else ""),
            "figures": list(figures.values())}
