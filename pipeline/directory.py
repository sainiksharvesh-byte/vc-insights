"""Brand directory: a compiled list of Indian companies and brands by industry (owner, offering, type, origin,
channels), imported from a spreadsheet so every listed brand gets a company page even before the news,
Wikidata or shelf data find it.

Only names and descriptive fields are kept. Market sizes and unit volumes in the source workbook have no
checkable links, so they are not imported or shown.

  data/companies/directory.json   {"source", "imported", "brands": [...], "mentions": [...]}

  python -m pipeline.directory import <workbook.xlsx>
"""
from __future__ import annotations

import re
import sys
from datetime import date

from .config import DATA_DIR
from .filestore import read_json, write_json

PATH = DATA_DIR / "companies" / "directory.json"
SOURCE = "India company and brand directory (compiled list, 2026)"

ROLES = {   # e-commerce directory sheet columns -> role shown on the company page
    2: "Mass and value leader", 3: "Premium or global brand", 4: "D2C or marketplace bestseller",
    5: "Platform private label", 1: "Platform",
}
SAME_AS = {   # directory spelling -> the name the database already uses
    "P&G": "Procter & Gamble", "SBI": "State Bank of India", "TOI": "The Times of India", "Times of India": "The Times of India",
    "LIC of India": "Life Insurance Corporation", "Kalyan": "Kalyan Jewellers", "Titan": "Titan Company",
    "Mahindra": "Mahindra & Mahindra", "Malabar Gold": "Malabar Gold and Diamonds", "New India": "New India Assurance",
    "United India": "United India Insurance", "GCMMF": "Amul", "Max Life": "Max Life Insurance", "Narayana": "Narayana Health",
    "HUFT": "Heads Up For Tails", "1mg": "Tata 1mg", "Union Bank": "Union Bank of India", "Oberoi": "Oberoi Hotels",
    "Westlife": "Westlife Foodworld", "Zee": "Zee Entertainment Enterprises", "Devyani Intl": "Devyani International",
    "Xiaomi / Redmi": "Xiaomi", "Vivo / iQOO": "Vivo", "Nothing / CMF": "Nothing", "JBL / Harman": "Harman",
    "ICICI Pru": "ICICI Prudential Life Insurance", "Kotak 811": "Kotak Mahindra Bank",
}

TYPES = {"Private Indian", "Listed Indian", "Global MNC", "Platform Private Label", "Public / NPCI", "Cooperative Indian"}


def _top_level(cell: str) -> list[str]:
    """Split at commas, semicolons and ' / ' between names, never inside brackets."""
    parts, depth, cur = [], 0, ""
    text = str(cell or "")
    for i, ch in enumerate(text):
        depth += ch == "("
        depth -= ch == ")" and depth > 0
        if depth == 0 and (ch in ",;" or ch == "/" and text[i + 1:i + 2] == " " and text[i - 1:i] == " "):
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    return parts + [cur]


NOT_A_BRAND = re.compile(r"^(?:etc|others?|and more|b2b sourcing|cabs|travel cover|flipkart parent|black|nan|action)$", re.I)


def split_names(cell) -> list[str]:
    """'IHCL (Taj), Marriott India, ITC Hotels' -> names. A bracket keeps its name on the entry
    ('Adani Wilmar (Fortune)') so matching can try both."""
    out = []
    for part in _top_level(cell):
        n = re.sub(r"\s+", " ", part).strip(" .")
        n = re.sub(r"^Amazon Brand\s*[–-]\s*", "", n)
        if n.count("(") != n.count(")"):
            n = re.sub(r"\s*[()].*$", "", n).strip(" .")
        if 2 < len(n) < 70 and not NOT_A_BRAND.match(n):
            out.append(n)
    return out


SUFFIXES = (" India", " Industries", " Company", " Group", " Limited", " Ltd", " Technologies", " Bank")
SHORT = [(r"\bSFB\b", "Small Finance Bank"), (r"\bAMC\b", "Asset Management"), (r"\bMF\b", "Mutual Fund"),
         (r"\bIntl\b", "International"), (r"\bPru\b", "Prudential")]


def variants(name: str) -> list[str]:
    """Ways the database may already spell a directory name, best first: as written, without the bracket,
    short forms written out, with or without a company suffix, each half of 'A / B', then the names
    inside the bracket as written (a brand such as Fortune is tried last, so it never outranks its owner)."""
    base = re.sub(r"\s*\([^)]*\)", "", name).strip()
    longf = base
    for rx, full in SHORT:
        longf = re.sub(rx, full, longf)
    core = [v for v in dict.fromkeys([name, base, longf]) if v]
    out = [v for v in [SAME_AS.get(name, "")] if v] + core
    for v in core:
        out += [v + s for s in SUFFIXES if not v.endswith(s)] + [v[:-len(s)] for s in SUFFIXES if v.endswith(s)]
    out += [x.strip() for x in base.split("/")] if "/" in base else []
    out += [y.strip() for x in re.findall(r"\(([^)]*)\)", name) for y in x.split(",")
            if len(y.strip()) > 3 and y.strip()[0].isupper()]
    return [v for v in dict.fromkeys(out) if len(v) > 1]


def site_industry(name: str) -> str:
    """The workbook's industry label -> the site's industry id ('Alcoholic beverages (Beer, wine and spirits)'
    -> 'alcobev'), or "" when it names none of them."""
    from .config import load_industries
    by_name = {v["name"].lower(): iid for iid, v in load_industries().items()}
    name = str(name or "").strip().lower()
    if name in by_name:
        return by_name[name]
    for n, iid in by_name.items():
        if n in name:
            return iid
    return ""


def import_xlsx(path: str) -> dict:
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    brands, mentions = [], []
    ws = wb["Master Company Database"]
    for r in ws.iter_rows(min_row=5, values_only=True):
        if not isinstance(r[0], int) or not r[1]:
            continue
        brands.append({"name": re.sub(r"\s+", " ", str(r[1])).strip(), "parent": (r[2] or "").strip(), "industry": site_industry(r[3]),
                       "offering": (r[4] or "").strip(), "type": r[5] if r[5] in TYPES else "",
                       "channels": (r[6] or "").strip(), "origin": (r[7] or "").strip()})
    if "E-Commerce Brands Directory" in wb.sheetnames:
        for r in wb["E-Commerce Brands Directory"].iter_rows(min_row=5, values_only=True):
            if not r[0] or str(r[0]).startswith(("TOTAL", "Note")):
                continue
            for col, role in ROLES.items():
                for n in split_names(r[col]):
                    mentions.append({"name": n, "industry": site_industry(r[0]), "role": role})
    if "Product-Level Sales Breakdown" in wb.sheetnames:
        for r in wb["Product-Level Sales Breakdown"].iter_rows(min_row=5, values_only=True):
            if r[0] and r[1] and r[6]:
                for n in split_names(r[6]):
                    mentions.append({"name": n, "industry": site_industry(r[0]), "role": "Leading brand in " + str(r[1]).strip()})
    if "India Market Master Data" in wb.sheetnames:
        for r in wb["India Market Master Data"].iter_rows(min_row=8, values_only=True):
            if isinstance(r[0], int) and r[12]:
                for n in split_names(r[12]):
                    mentions.append({"name": n, "industry": site_industry(r[1]), "role": "Industry leader"})
    seen, uniq = set(), []
    for m in mentions:
        k = (m["name"].lower(), m["industry"], m["role"])
        if k not in seen:
            seen.add(k)
            uniq.append(m)
    out = {"source": SOURCE, "imported": date.today().isoformat(), "brands": brands, "mentions": uniq}
    write_json(PATH, out)
    return out


def load() -> dict:
    return read_json(PATH, {}) or {}


def names() -> list[str]:
    d = load()
    return sorted({b["name"] for b in d.get("brands", [])} | {m["name"] for m in d.get("mentions", [])})


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "import":
        d = import_xlsx(sys.argv[2])
        print(len(d["brands"]), "brands,", len(d["mentions"]), "mentions,", len(names()), "distinct names")
    else:
        print(__doc__)
