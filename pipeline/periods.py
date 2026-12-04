"""Turn the many ways Indian sources write dates into one standard form.

fiscal_year -> 'FY2022-23'
month       -> '2023-04'
"""
from __future__ import annotations

import re
from datetime import date, datetime

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def parse_period(label) -> tuple[str, str] | None:
    """Return (period, period_type) or None if the label is not understood."""
    if isinstance(label, (datetime, date)):
        return f"{label.year:04d}-{label.month:02d}", "month"
    s = str(label).strip()
    if not s:
        return None

    # Fiscal year: 2016-17, FY 2016-17, 2016-2017, FY17
    m = re.fullmatch(r"(?:FY\s*)?(\d{4})\s*[-/–]\s*(\d{2}|\d{4})", s, re.I)
    if m:
        start = int(m.group(1))
        end = int(m.group(2)[-2:])
        if (start + 1) % 100 == end:
            return f"FY{start}-{end:02d}", "fiscal_year"

    # Month name + year: April 2023, Apr-23, Apr'23, Apr 2023
    m = re.fullmatch(r"([A-Za-z]{3,9})[\s\-'’,]*(\d{2}|\d{4})", s)
    if m and m.group(1)[:3].lower() in MONTHS:
        year = int(m.group(2))
        year = year + 2000 if year < 100 else year
        return f"{year:04d}-{MONTHS[m.group(1)[:3].lower()]:02d}", "month"

    # ISO-ish: 2023-04, 2023-04-01, 01/04/2023
    m = re.fullmatch(r"(\d{4})-(\d{1,2})(?:-\d{1,2})?", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}", "month"
    m = re.fullmatch(r"\d{1,2}[/-](\d{1,2})[/-](\d{4})", s)
    if m:
        return f"{int(m.group(2)):04d}-{int(m.group(1)):02d}", "month"
    return None


def parse_filing_period(label: str) -> tuple[str, str] | None:
    """Periods as written in DRHPs.

    'Fiscal 2026', 'FY 2026', 'FY26', 'Financial Year 2025-26' -> ('FY2025-26', 'fiscal_year')
    'three months ended June 30, 2026'                         -> ('3M to 2026-06', 'partial')
    'as of March 31, 2026'                                     -> ('2026-03-31', 'point')
    Falls back to parse_period for other forms.
    """
    s = " ".join(str(label).split())
    # Quarters: 'Q1-FY2026', 'Q2 FY2027', 'FY2026 Q1', 'CY2025-Q2'
    m = (re.fullmatch(r"q([1-4])\s*[-\s]?\s*(fy|cy)\s*'?(\d{2}|\d{4})", s, re.I) or
         re.fullmatch(r"(fy|cy)\s*'?(\d{2}|\d{4})\s*[-\s]?\s*q([1-4])", s, re.I))
    if m:
        g = m.groups()
        q, pre, y = (g[0], g[1], g[2]) if g[0].isdigit() else (g[2], g[0], g[1])
        return f"{pre.upper()}{_year(y)}-Q{q}", "quarter"
    r = _parse_range_or_projection(s)
    if r:
        return r
    m = re.fullmatch(r"(?:fiscal(?: year)?|financial year|fy)\s*'?(\d{4}|\d{2})", s, re.I)
    if m:
        end = int(m.group(1))
        end = end + 2000 if end < 100 else end
        return f"FY{end - 1}-{end % 100:02d}", "fiscal_year"
    m = re.fullmatch(r"(?:fiscal(?: year)?|financial year)\s*(\d{4}\s*[-–]\s*\d{2,4})", s, re.I)
    if m:
        return parse_period(m.group(1))
    m = re.search(r"(three|six|nine|3|6|9)[\s-]*months?\s+(?:period\s+)?ended\s+([A-Za-z]+)\s+\d{1,2},?\s+(\d{4})",
                  s, re.I)
    if m:
        n = {"three": 3, "six": 6, "nine": 9}.get(m.group(1).lower(), m.group(1))
        mon = MONTHS.get(m.group(2)[:3].lower())
        if mon:
            return f"{n}M to {m.group(3)}-{mon:02d}", "partial"
    m = re.search(r"(?:as (?:of|at|on)\s+)?([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})", s, re.I)
    if m and m.group(1)[:3].lower() in MONTHS:
        return f"{m.group(3)}-{MONTHS[m.group(1)[:3].lower()]:02d}-{int(m.group(2)):02d}", "point"
    return parse_period(s)


_PREFIX = r"(fy|cy|fiscal(?: year)?|financial year|calendar year)?\s*'?"


def _year(text: str, like: int | None = None) -> int:
    y = int(text)
    if y >= 100:
        return y
    return (like // 100) * 100 + y if like else 2000 + y


def _parse_range_or_projection(s: str) -> tuple[str, str] | None:
    """Industry-report periods.

    'FY2025-FY2030F', 'FY25-30', 'Fiscal 2025 to Fiscal 2030'  -> ('FY2025-FY2030', 'range')
    'CY2020-CY2025'                                           -> ('CY2020-CY2025', 'range')
    'FY2030P', 'Fiscal 2030F', 'FY30E'                         -> ('FY2029-30', 'fiscal_year_projected')
    'CY2025'                                                  -> ('CY2025', 'calendar_year')
    FY years are named by their end year, as Indian filings do. A consecutive pair like
    '2016-17' is one fiscal year, not a range, and is left to the other rules.
    """
    m = re.fullmatch(_PREFIX + r"(\d{2}|\d{4})\s*[epf]?\s*(?:-|–|to)\s*" + _PREFIX +
                     r"(\d{2}|\d{4})\s*[epf]?", s, re.I)
    if m:
        a = _year(m.group(2))
        b = _year(m.group(4), like=a)
        if b - a >= 2:
            cal = "cy" in (m.group(1) or "").lower() or "calendar" in (m.group(1) or "").lower()
            return (f"CY{a}-CY{b}" if cal else f"FY{a}-FY{b}"), "range"
        return None
    m = re.fullmatch(_PREFIX + r"(\d{2}|\d{4})\s*([epf])?", s, re.I)
    if m and (m.group(1) or m.group(3)):
        pre = (m.group(1) or "").lower()
        y = _year(m.group(2))
        if "cy" in pre or "calendar" in pre:
            return f"CY{y}", "calendar_year_projected" if m.group(3) else "calendar_year"
        if m.group(3):   # 'E', 'F' or 'P': estimate, forecast or projection
            if pre:
                return f"FY{y - 1}-{y % 100:02d}", "fiscal_year_projected"
            return str(y), "year_projected"
    return None


def parse_indian_date(s: str) -> str | None:
    """'Dec 03, 2026' -> '2026-12-03'."""
    for fmt in ("%b %d, %Y", "%d %b %Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None
