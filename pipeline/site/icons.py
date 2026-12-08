"""Small line icons (24x24, drawn as strokes) in a muted colour.

icon("bag", "blue") -> <span class="ic" ...><svg>...</svg></span>
Colours are names of the palette in style.css (--c-blue, --c-green, ...), so dark mode adapts.
"""
from __future__ import annotations

P = {
    # money and finance
    "card": '<rect x="3" y="6" width="18" height="13" rx="2.5"/><path d="M3 10.5h18M7 15h4"/>',
    "coins": '<ellipse cx="9" cy="7.5" rx="5" ry="2.5"/><path d="M4 7.5v4c0 1.4 2.2 2.5 5 2.5s5-1.1 5-2.5v-4"/>'
             '<path d="M10 16.2c.9 1 2.7 1.8 5 1.8 2.8 0 5-1.1 5-2.5v-4c0-1.4-2.2-2.5-5-2.5"/>',
    "bank": '<path d="M3 9.5 12 4l9 5.5M5 10v7M9.7 10v7M14.3 10v7M19 10v7M3 20h18"/>',
    "shield": '<path d="M12 3.5 19 6v5.5c0 4.4-3 7.8-7 9-4-1.2-7-4.6-7-9V6z"/><path d="m9 12 2 2 4-4"/>',
    "trend": '<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
    "layers": '<path d="m12 3.5 9 4.5-9 4.5L3 8z"/><path d="m3 12 9 4.5 9-4.5M3 16l9 4.5 9-4.5"/>',
    "wallet": '<path d="M4 7.5V17a2 2 0 0 0 2 2h13V9H6a2 2 0 0 1-2-1.5zM4 7.5A2 2 0 0 1 6 5.5h11V9"/><circle cx="15.5" cy="14" r="1"/>',
    # consumer goods
    "sparkle": '<path d="M12 3.5l1.9 5.1L19 10.5l-5.1 1.9L12 17.5l-1.9-5.1L5 10.5l5.1-1.9z"/><path d="M19 3v3M17.5 4.5h3M5 17v3M3.5 18.5h3"/>',
    "shirt": '<path d="M8.5 4 4 6.5l1.8 4L8 9.6V20h8V9.6l2.2.9 1.8-4L15.5 4a3.5 3.5 0 0 1-7 0z"/>',
    "shoe": '<path d="M3 16.5V8h5l1.5 3 5 1.5 4.5 1.6A2 2 0 0 1 20.5 16v.5zM3 19.5h17.5M9.5 11l-1.5 2M12.3 11.9l-1.3 2"/>',
    "gem": '<path d="M6.5 4.5h11L21 9.5 12 20 3 9.5z"/><path d="M3 9.5h18M9.5 4.5 8 9.5l4 10.5 4-10.5-1.5-5"/>',
    "glasses": '<circle cx="6.5" cy="14" r="3.5"/><circle cx="17.5" cy="14" r="3.5"/><path d="M10 14h4M3 13 5 6.5M21 13l-2-6.5"/>',
    "cup": '<path d="M5 8.5h11v5a5 5 0 0 1-5 5h-1a5 5 0 0 1-5-5z"/><path d="M16 10h1.5a2.5 2.5 0 0 1 0 5H16M8 3.5c0 1.5 1 1.5 1 3M11.5 3.5c0 1.5 1 1.5 1 3"/>',
    "wine": '<path d="M7.5 3.5h9l.5 4.5a5 5 0 0 1-10 0zM12 13v7M8.5 20.5h7M7.3 7.5h9.4"/>',
    "heart": '<path d="M12 20s-7.5-4.6-7.5-10A4.5 4.5 0 0 1 12 7.2 4.5 4.5 0 0 1 19.5 10c0 5.4-7.5 10-7.5 10z"/><path d="M7 12h2.5l1.2-2 2 4 1.3-2H17"/>',
    "home": '<path d="M4 11 12 4.5 20 11v8.5H4z"/><path d="M10 19.5V14h4v5.5"/>',
    "phone": '<rect x="6.5" y="3" width="11" height="18" rx="2.5"/><path d="M11 17.5h2"/>',
    "baby": '<circle cx="12" cy="12" r="8.5"/><path d="M9 14.5c1.6 1.4 4.4 1.4 6 0M9 10h.01M15 10h.01M12 3.5c-1 1-1 2.2 0 3"/>',
    "paw": '<circle cx="6" cy="11" r="1.8"/><circle cx="9.5" cy="6.5" r="1.8"/><circle cx="14.5" cy="6.5" r="1.8"/><circle cx="18" cy="11" r="1.8"/>'
           '<path d="M8 17.5c0-2.6 1.8-5 4-5s4 2.4 4 5c0 1.6-1.3 2.5-2.7 2-.5-.2-.9-.3-1.3-.3s-.8.1-1.3.3c-1.4.5-2.7-.4-2.7-2z"/>',
    "fork": '<path d="M7 3.5V10a2 2 0 0 0 2 2v8.5M11 3.5V10a2 2 0 0 1-2 2M9 3.5V8M17 20.5V3.5c-2 1.2-3 3.6-3 6.5v3.5h3"/>',
    "bag": '<path d="M5 8h14l-1 12.5H6z"/><path d="M9 10V7a3 3 0 0 1 6 0v3"/>',
    "plane": '<path d="M10.5 13.5 4 11l1.5-1.5 7 .8 3.8-3.8c.8-.8 2.2-1 2.8-.4s.4 2-.4 2.8l-3.8 3.8.8 7L14.2 21l-2.5-6.5-3.2 3.2.3 2.3-1.3 1.3-1.2-3.4L3 16.7l1.3-1.3 2.3.3z"/>',
    "book": '<path d="M4 5.5A2 2 0 0 1 6 3.5h13v14H6a2 2 0 0 0-2 2zM4 19.5a2 2 0 0 0 2 2h13v-4"/><path d="M8.5 8h6"/>',
    "cross": '<rect x="3.5" y="3.5" width="17" height="17" rx="4"/><path d="M12 8v8M8 12h8"/>',
    "play": '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="m10.5 9.2 4.5 2.8-4.5 2.8z"/>',
    "car": '<path d="M5 16.5V12l2-4.5h10l2 4.5v4.5M3.5 12h17M5 16.5h14"/><circle cx="7.5" cy="16.5" r="1.8"/><circle cx="16.5" cy="16.5" r="1.8"/>',
    "grid": '<rect x="4" y="4" width="6.5" height="6.5" rx="1.5"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.5"/>'
            '<rect x="4" y="13.5" width="6.5" height="6.5" rx="1.5"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.5"/>',
    # page sections
    "pulse": '<path d="M3 12h4l2.5-6 5 12 2.5-6h4"/>',
    "crown": '<path d="M4 17.5 3 7.5l5 4 4-6.5 4 6.5 5-4-1 10z"/><path d="M4 20.5h16"/>',
    "rocket": '<path d="M14.5 4.5c2.5-1 5-1 5-1s0 2.5-1 5L13 14l-3-3z"/><path d="M10 11 6 10.5 4 13l4 1M13 14l.5 4L11 20l-1-4M7 17c-1 .5-2 2.5-2 2.5S7 19 7.5 18"/>',
    "cart": '<path d="M3.5 4.5h2.5l2.2 10.5h10l2-7.5H7"/><circle cx="9.5" cy="19" r="1.4"/><circle cx="17" cy="19" r="1.4"/>',
    "chart": '<path d="M4 20.5h16M7 16.5V11M12 16.5V6.5M17 16.5v-8"/>',
    "pie": '<path d="M12 3.5v8.5h8.5A8.5 8.5 0 1 1 12 3.5z"/><path d="M15 3.8A8.5 8.5 0 0 1 20.2 9H15z"/>',
    "swap": '<path d="M4 8h14l-3.5-3.5M20 16H6l3.5 3.5"/>',
    "doc": '<path d="M6 3.5h8l4.5 4.5v12.5H6z"/><path d="M14 3.5V8h4.5M9 12.5h6M9 16h6"/>',
    "building": '<rect x="5" y="3.5" width="14" height="17" rx="1.5"/><path d="M9 7.5h.01M12 7.5h.01M15 7.5h.01M9 11h.01M12 11h.01M15 11h.01M10 20.5v-4h4v4"/>',
    "scale": '<path d="M12 4v16.5M7 20.5h10M5 7.5h14M12 4.5 5 7.5 2.5 13.5a2.5 2.5 0 0 0 5 0L5 7.5M19 7.5l-2.5 6a2.5 2.5 0 0 0 5 0z"/>',
    "check": '<rect x="4" y="3.5" width="16" height="17" rx="2.5"/><path d="m8 9 1.5 1.5L12 8M8 15l1.5 1.5L12 14M14.5 9.5H17M14.5 15.5H17"/>',
    "bulb": '<path d="M9 17.5h6M10 20.5h4M12 3.5a5.5 5.5 0 0 0-3.2 10c.7.5 1.2 1.3 1.2 2.2v1.8h4v-1.8c0-.9.5-1.7 1.2-2.2A5.5 5.5 0 0 0 12 3.5z"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6"/><path d="m15 15 5.5 5.5"/>',
    "bolt": '<path d="M13 3 5 13.5h6L10 21l8-10.5h-6z"/>',
    "people": '<circle cx="9" cy="8.5" r="3.5"/><path d="M2.5 19.5c.7-3.2 3.3-5 6.5-5s5.8 1.8 6.5 5"/><circle cx="17" cy="9" r="2.5"/><path d="M16.5 14.6c2.4.2 4.3 1.8 5 4.4"/>',
    "gear": '<circle cx="12" cy="12" r="3"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1"/>',
}

# industry id -> (icon, colour)
INDUSTRY = {
    "payments": ("card", "blue"), "digital_lending": ("coins", "green"), "nbfc_lending": ("wallet", "teal"),
    "insurance": ("shield", "indigo"), "wealth_broking": ("trend", "mint"), "banking": ("bank", "blue"),
    "fintech_infrastructure": ("layers", "purple"), "beauty_personal_care": ("sparkle", "pink"),
    "fashion_apparel": ("shirt", "purple"), "footwear": ("shoe", "brown"), "jewellery_accessories": ("gem", "cyan"),
    "eyewear": ("glasses", "gray"), "food_beverage": ("cup", "orange"), "alcoholic_beverages": ("wine", "red"),
    "health_wellness": ("heart", "red"), "home_kitchen": ("home", "orange"), "consumer_electronics": ("phone", "gray"),
    "baby_kids": ("baby", "yellow"), "pet_care": ("paw", "brown"), "restaurants_food_service": ("fork", "orange"),
    "ecommerce_quick_commerce": ("bag", "green"), "travel_hospitality": ("plane", "cyan"), "education": ("book", "indigo"),
    "healthcare_services": ("cross", "red"), "media_entertainment": ("play", "pink"), "mobility": ("car", "teal"),
    "other": ("grid", "gray"),
}

# product-page section id -> (icon, colour)
SECTION = {
    "summary": ("bulb", "purple"), "now": ("pulse", "red"), "players": ("crown", "yellow"), "entrants": ("rocket", "green"),
    "buying": ("cart", "pink"), "trends": ("chart", "orange"), "market": ("pie", "teal"),
    "alternatives": ("swap", "purple"), "research": ("doc", "indigo"), "filings": ("building", "blue"),
    "regulation": ("scale", "gray"), "checklist": ("check", "green"),
    "idea": ("bulb", "yellow"), "data": ("chart", "blue"), "papers": ("doc", "indigo"), "overview": ("chart", "blue"),
    "all": ("grid", "gray"), "coverage": ("layers", "teal"), "hot": ("trend", "orange"), "deals": ("coins", "green"),
    "industries": ("grid", "gray"), "companies": ("building", "blue"), "profile": ("building", "blue"),
    "investments": ("coins", "green"), "competitors": ("swap", "purple"),
    "evidence": ("search", "teal"), "gaps": ("search", "purple"), "thesis": ("bulb", "pink"), "investors": ("coins", "green"),
    "opps": ("rocket", "orange"), "radar": ("trend", "orange"), "watch": ("sparkle", "yellow"), "crowded": ("people", "red"),
    "cooling": ("chart", "gray"), "space": ("sparkle", "green"), "untested": ("doc", "indigo"), "method": ("gear", "gray"),
}


def icon(name: str, color: str = "blue", size: str = "") -> str:
    return (f'<span class="ic{" " + size if size else ""}" style="--c:var(--c-{color})" aria-hidden="true">'
            f'<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8">'
            f'{P.get(name, P["grid"])}</svg></span>')


def industry_icon(iid: str, size: str = "") -> str:
    name, color = INDUSTRY.get(iid, INDUSTRY["other"])
    return icon(name, color, size)
