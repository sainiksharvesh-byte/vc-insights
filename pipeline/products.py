"""The product taxonomy (config/products.toml) and the text matching that links things to it.

A product is identified by its `terms`. Matching is on whole words and is case-insensitive,
except for short all-capital terms (UPI, OTT, SIP, COD), which must match in capitals so
"sip" or "cod" in ordinary text does not count.
"""
from __future__ import annotations

import re
from functools import lru_cache

from .config import load_products, load_theories


def _term_pattern(term: str) -> re.Pattern:
    body = re.escape(term).replace(r"\ ", r"[\s-]+").replace(r"\-", r"[\s-]?")
    flags = 0 if (term.isupper() and len(term) <= 5) else re.IGNORECASE
    return re.compile(rf"(?<![\w]){body}s?(?![\w])", flags)


@lru_cache(maxsize=None)
def product_patterns() -> dict[str, list[re.Pattern]]:
    return {pid: [_term_pattern(t) for t in p["terms"]] for pid, p in load_products().items()}


@lru_cache(maxsize=None)
def theory_patterns() -> dict[str, list[re.Pattern]]:
    return {tid: [re.compile(p, re.IGNORECASE) for p in t["patterns"]] for tid, t in load_theories().items()}


def mentions(text: str, product_id: str) -> bool:
    """True if `text` names the product (any of its terms)."""
    return bool(text) and any(p.search(text) for p in product_patterns()[product_id])


def count_mentions(text: str, product_id: str) -> int:
    return sum(len(p.findall(text or "")) for p in product_patterns()[product_id])


def products_in(text: str, industry: str | None = None) -> list[str]:
    """Products named in `text`; limited to one industry if given."""
    prods = load_products()
    return [pid for pid in product_patterns()
            if (industry is None or prods[pid]["industry"] == industry) and mentions(text, pid)]


def theories_in(text: str) -> list[str]:
    """Theory ids whose name or key construct appears in `text`."""
    if not text:
        return []
    return [tid for tid, pats in theory_patterns().items() if any(p.search(text) for p in pats)]


ANGLE = {
    # what a VC wants to know about the customer, by sector
    "fintech": "(adoption OR intention OR usage OR trust OR consumer OR consumers OR customer OR customers "
               "OR behaviour OR behavior OR users)",
    "default": "(consumer OR consumers OR purchase OR buying OR preference OR preferences OR behaviour "
               "OR behavior OR customer OR customers OR intention OR loyalty OR demand)",
}


def search_query(product: dict, sector: str) -> str:
    """OpenAlex title-and-abstract query: the product AND India AND the consumer angle.

    Commas separate OpenAlex filters, so they are removed from terms."""
    terms = product.get("search") or product["terms"]
    ors = " OR ".join(f'"{t.replace(",", "")}"' if " " in t or "-" in t else t.replace(",", "") for t in terms)
    return f"({ors}) AND (India OR Indian) AND {ANGLE.get(sector, ANGLE['default'])}"
