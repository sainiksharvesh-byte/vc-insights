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


@lru_cache(maxsize=None)
def _index() -> tuple[dict[str, str], dict[str, list[tuple[str, ...]]]]:
    """industry per product, and per term its letter/digit pieces. A text can only match a term if every
    piece occurs in it (as a substring, any case), so the regular expression runs only for those."""
    prods = load_products()
    need = {pid: [tuple(re.findall(r"[a-z0-9]+", t.lower())) for t in p["terms"]] for pid, p in prods.items()}
    return {pid: p["industry"] for pid, p in prods.items()}, need


@lru_cache(maxsize=None)
def _word_index() -> tuple[dict[str, list[tuple[str, int]]], dict[str, int]]:
    """word -> (product, term number) for terms whose first word, or first words run together ("ecommerce"
    for "e-commerce", "momand" for "mom-and-pop"), is that word; and each product's position, for the usual order."""
    _, need = _index()
    idx: dict[str, list[tuple[str, int]]] = {}
    for pid, terms in need.items():
        for ti, pieces in enumerate(terms):
            if not pieces:
                continue
            for key in {"".join(pieces[:k]) for k in range(1, len(pieces) + 1)}:     # "mom", "momand", "momandpop"…
                idx.setdefault(key, []).append((pid, ti))
    return idx, {pid: i for i, pid in enumerate(need)}


def products_in(text: str, industry: str | None = None) -> list[str]:
    """Products named in `text`; limited to one industry if given. Words of the text are looked up in an
    index of term words, and only those candidates are checked with the term's regular expression."""
    if not text:
        return []
    ind, need = _index()
    idx, order = _word_index()
    low = text.lower()
    words = set(re.findall(r"[a-z0-9]+", low))
    words |= {w[:-1] for w in words if w.endswith("s")}          # plurals: "shampoos" can match "shampoo"
    pats = product_patterns()
    found = set()
    for w in words:
        for pid, ti in idx.get(w, ()):
            if pid in found or (industry is not None and ind[pid] != industry):
                continue
            pieces = need[pid][ti]
            if all(x in low for x in pieces) and pats[pid][ti].search(text):
                found.add(pid)
    return sorted(found, key=order.get)


@lru_cache(maxsize=None)
def theories_version() -> str:
    """Changes whenever a theory or its patterns change: papers tagged with an older version are re-tagged."""
    import hashlib
    return hashlib.sha1(repr(sorted((t, v["patterns"]) for t, v in load_theories().items())).encode()).hexdigest()[:10]


def theories_in(text: str) -> list[str]:
    """Theory ids whose name or key construct appears in `text`."""
    if not text:
        return []
    return [tid for tid, pat in _theory_any().items() if pat.search(text)]


@lru_cache(maxsize=None)
def _theory_any() -> dict[str, re.Pattern]:
    """One pattern per theory (its patterns joined), so tagging a paper is one search per theory."""
    return {tid: re.compile("|".join(f"(?:{p})" for p in t["patterns"]), re.IGNORECASE) for tid, t in load_theories().items()}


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
