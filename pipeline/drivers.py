"""What decides buying behaviour for a product, from its research papers.

A driver counts for a paper when the paper's key findings (sentences copied from the
abstract) name it, e.g. "price and ingredients significantly influence purchase intention".
The website shows, per product, how many papers found each driver, with the sentences as
evidence. Rule-based and checkable: nothing is summarised by a model.
"""
from __future__ import annotations

import re

DRIVERS = [
    ("price", "Price and affordability", r"\b(price|prices|pricing|afford\w*|cost|cheap\w*|value for money|discounts?|offers?|promotions?)\b"),
    ("quality", "Quality and performance", r"\b(quality|performance|effective\w*|efficacy|results?-oriented|durab\w+|reliab\w+)\b"),
    ("brand", "Brand image, trust and loyalty", r"\b(brand (?:image|trust|loyalty|equity|name|awareness|reputation)|trust\w*|brand)\b"),
    ("ingredients", "Ingredients, natural and chemical-free", r"\b(ingredients?|natural|herbal|ayurved\w+|organic|chemical[- ]free|toxin|paraben|sulphate|sulfate)\b"),
    ("health", "Health and safety", r"\b(health\w*|safety|safe|nutrition\w*|hygien\w+|side[- ]effects?|wellness|immunity)\b"),
    ("convenience", "Convenience and availability", r"\b(convenien\w+|availability|available|accessib\w+|ease of use|easy to use|time[- ]saving|delivery)\b"),
    ("social", "Family, friends and social influence", r"\b(social influence|subjective norms?|peers?|family|friends|reference groups?|word[- ]of[- ]mouth|social pressure)\b"),
    ("digital", "Social media and influencers", r"\b(social media|influencers?|instagram|youtube|online reviews?|e-?wom|user[- ]generated|celebrit\w+)\b"),
    ("advertising", "Advertising and promotion", r"\b(advertis\w+|ads?\b|commercials?|promotion\w*|campaigns?|marketing communication)\b"),
    ("packaging", "Packaging and labelling", r"\b(packag\w+|labels?|labell?ing|pack sizes?|sachets?)\b"),
    ("sustainability", "Sustainability and ethics", r"\b(sustainab\w+|eco[- ]friendly|environment\w*|green|ethical|recycl\w+|cruelty[- ]free)\b"),
    ("appearance", "Appearance, self-image and status", r"\b(appearance|self[- ]image|self[- ]esteem|status|prestige|attractive\w*|looks?|beauty)\b"),
    ("risk", "Perceived risk, privacy and security", r"\b(perceived risk|risks?|privacy|security|secure|fraud)\b"),
    ("usefulness", "Usefulness and ease (technology)", r"\b(perceived usefulness|usefulness|ease of use|effort expectancy|performance expectancy)\b"),
    ("habit", "Habit and familiarity", r"\b(habit\w*|familiar\w*|routine|past experience)\b"),
    ("income", "Income, age and demographics", r"\b(income|age|gender|education|occupation|demographic\w*|urban|rural)\b"),
    ("taste", "Taste, smell and sensory appeal", r"\b(taste|flavou?rs?|aroma|fragrance|smell|texture|sensory)\b"),
    ("innovation", "Innovation and new features", r"\b(innovat\w+|novelty|new features?|technology features)\b"),
]
DRIVER_RE = [(k, name, re.compile(rx, re.I)) for k, name, rx in DRIVERS]
NAMES = {k: name for k, name, _ in DRIVERS}


def drivers_in(paper: dict) -> dict[str, str]:
    """{driver: evidence sentence} found in a paper's key findings."""
    out: dict[str, str] = {}
    for s in paper.get("findings") or []:
        for k, _, rx in DRIVER_RE:
            if k not in out and rx.search(s):
                out[k] = s
    return out


def drivers_for(papers: list[dict]) -> list[dict]:
    """[{key, name, papers, evidence: [(sentence, paper)]}] sorted by number of papers."""
    agg: dict[str, dict] = {}
    for p in papers:
        for k, s in drivers_in(p).items():
            a = agg.setdefault(k, {"key": k, "name": NAMES[k], "papers": 0, "evidence": []})
            a["papers"] += 1
            if len(a["evidence"]) < 4:
                a["evidence"].append((s, p))
    return sorted(agg.values(), key=lambda a: -a["papers"])
