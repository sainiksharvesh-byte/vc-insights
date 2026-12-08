"""How a study was done, read from its abstract by fixed rules: method, sample size, where in India,
and who was studied. Nothing is inferred by a model; each label names the words that triggered it.

Used for each product's "How it has been studied" section (the evidence base behind the buying
drivers) and for the research-gaps page: products where business activity is high but evidence is
thin, where no experiment or no study outside one region exists, and theories used across a
category but never tested on one of its products.
"""
from __future__ import annotations

import re
from collections import Counter
from statistics import median

METHODS = [
    ("survey", "Survey or questionnaire", r"\b(survey|questionnaire|likert|respondents?)\b"),
    ("sem", "Structural equation modelling", r"\b(structural equation|SEM|PLS[- ]SEM|smart ?pls|AMOS|path analysis)\b"),
    ("regression", "Regression", r"\b(regression|logit|probit|tobit)\b"),
    ("factor", "Factor analysis", r"\b(factor analysis|EFA|CFA|principal component)\b"),
    ("tests", "Group comparison tests", r"\b(ANOVA|chi[- ]square|t[- ]test|Mann[- ]Whitney|Kruskal)\b"),
    ("experiment", "Experiment", r"\b(experiment(?:s|al)?|randomi[sz]ed|RCT|treatment group|control group|between[- ]subjects|eye[- ]tracking)\b"),
    ("qualitative", "Interviews or focus groups", r"\b(interviews?|focus groups?|qualitative|ethnograph\w*|grounded theory|thematic analysis)\b"),
    ("case", "Case study", r"\b(case study|case studies)\b"),
    ("review", "Literature review or meta-analysis", r"\b(literature review|systematic review|meta[- ]analysis|bibliometric|review of literature)\b"),
    ("secondary", "Secondary or market data", r"\b(secondary data|panel data|time series|annual reports|sales data|scanner data|NSSO|NFHS|census data)\b"),
    ("text", "Text mining or machine learning", r"\b(text mining|sentiment analysis|machine learning|topic model\w*|online reviews|tweets|twitter data)\b"),
    ("conjoint", "Conjoint or choice modelling", r"\b(conjoint|discrete choice|choice experiment|willingness to pay|WTP)\b"),
]
_METHODS = [(k, n, re.compile(rx, re.I if not re.search(r"[A-Z]{3}", rx) else 0)) for k, n, rx in METHODS]
# acronyms must match in capitals, words in any case
_METHODS = [(k, n, re.compile(rx.replace("SEM", "(?-i:SEM)").replace("PLS", "(?-i:PLS)").replace("AMOS", "(?-i:AMOS)")
                              .replace("EFA", "(?-i:EFA)").replace("CFA", "(?-i:CFA)").replace("ANOVA", "(?-i:ANOVA)")
                              .replace("RCT", "(?-i:RCT)").replace("NSSO", "(?-i:NSSO)").replace("NFHS", "(?-i:NFHS)")
                              .replace("WTP", "(?-i:WTP)"), re.I)) for k, n, rx in METHODS]

GROUPS = [
    ("students", "Students", r"\b(students?|undergraduates?|college[- ]goers?)\b"),
    ("youth", "Young adults and Gen Z", r"\b(youth|young (?:adults?|consumers?|people)|gen(?:eration)? ?z|teen\w*|adolescents?)\b"),
    ("millennials", "Millennials", r"\b(millennials?|generation y|gen y)\b"),
    ("women", "Women", r"\b(women|female (?:consumers?|respondents?)|housewives|mothers|homemakers)\b"),
    ("rural", "Rural consumers", r"\b(rural|villages?|villagers)\b"),
    ("urban", "Urban consumers", r"\b(urban|metro(?:politan)? cit\w+|tier[- ]?(?:1|i|one))\b"),
    ("small_towns", "Tier 2 and 3 towns", r"\b(tier[- ]?(?:2|3|ii|iii|two|three)|semi[- ]urban|small towns?)\b"),
    ("elderly", "Older adults", r"\b(elderly|older (?:adults|people|consumers)|senior citizens?|aged (?:above |over )?(?:60|65)|retirees?|pensioners?)\b"),
    ("parents", "Parents and children", r"\b(parents?|children|kids)\b"),
    ("retailers", "Retailers and kiranas", r"\b(retailers?|kirana\w*|shopkeepers?|store owners?)\b"),
    ("msme", "Small businesses (MSMEs)", r"\b(MSMEs?|SMEs?|small businesses|micro enterprises?|merchants?)\b"),
    ("farmers", "Farmers", r"\b(farmers?|agricultur\w+ households)\b"),
    ("patients", "Patients", r"\b(patients?)\b"),
    ("online", "Online shoppers and app users", r"\b(online (?:shoppers?|buyers?|consumers?|customers?)|app users?|internet users?|e[- ]shoppers?)\b"),
]
_GROUPS = [(k, n, re.compile(rx.replace("MSMEs?", "(?-i:MSMEs?)").replace("SMEs?", "(?-i:SMEs?)"), re.I)) for k, n, rx in GROUPS]

STATES = ["Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa", "Gujarat", "Haryana",
          "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya",
          "Mizoram", "Nagaland", "Odisha", "Orissa", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura",
          "Uttar Pradesh", "Uttarakhand", "West Bengal", "Delhi", "NCR", "Jammu and Kashmir", "Kashmir", "Puducherry",
          "Chandigarh", "Ladakh"]
CITIES = {"Mumbai": "Maharashtra", "Pune": "Maharashtra", "Nagpur": "Maharashtra", "Nashik": "Maharashtra",
          "Aurangabad": "Maharashtra", "Bangalore": "Karnataka", "Bengaluru": "Karnataka", "Mysore": "Karnataka",
          "Mysuru": "Karnataka", "Chennai": "Tamil Nadu", "Coimbatore": "Tamil Nadu", "Madurai": "Tamil Nadu",
          "Tiruchirappalli": "Tamil Nadu", "Hyderabad": "Telangana", "Kolkata": "West Bengal", "Ahmedabad": "Gujarat",
          "Surat": "Gujarat", "Vadodara": "Gujarat", "Jaipur": "Rajasthan", "Lucknow": "Uttar Pradesh", "Kanpur": "Uttar Pradesh",
          "Varanasi": "Uttar Pradesh", "Noida": "Delhi", "Gurgaon": "Delhi", "Gurugram": "Delhi", "Ghaziabad": "Delhi",
          "New Delhi": "Delhi", "Bhopal": "Madhya Pradesh", "Indore": "Madhya Pradesh", "Patna": "Bihar",
          "Bhubaneswar": "Odisha", "Kochi": "Kerala", "Cochin": "Kerala", "Thiruvananthapuram": "Kerala", "Trivandrum": "Kerala",
          "Kozhikode": "Kerala", "Ludhiana": "Punjab", "Amritsar": "Punjab", "Guwahati": "Assam", "Dehradun": "Uttarakhand",
          "Visakhapatnam": "Andhra Pradesh", "Vijayawada": "Andhra Pradesh", "Ranchi": "Jharkhand", "Raipur": "Chhattisgarh",
          "Shimla": "Himachal Pradesh", "Srinagar": "Jammu and Kashmir", "Jammu": "Jammu and Kashmir", "Mangalore": "Karnataka"}
ALIAS = {"Orissa": "Odisha", "NCR": "Delhi", "Kashmir": "Jammu and Kashmir"}
REGION = {"North": {"Delhi", "Punjab", "Haryana", "Uttar Pradesh", "Uttarakhand", "Himachal Pradesh", "Jammu and Kashmir",
                    "Rajasthan", "Chandigarh", "Ladakh"},
          "South": {"Karnataka", "Kerala", "Tamil Nadu", "Andhra Pradesh", "Telangana", "Puducherry"},
          "East and North-east": {"West Bengal", "Odisha", "Bihar", "Jharkhand", "Assam", "Arunachal Pradesh", "Manipur",
                                  "Meghalaya", "Mizoram", "Nagaland", "Sikkim", "Tripura"},
          "West and Central": {"Maharashtra", "Gujarat", "Goa", "Madhya Pradesh", "Chhattisgarh"}}
_PLACE = re.compile(r"\b(" + "|".join(re.escape(x) for x in sorted([*STATES, *CITIES], key=len, reverse=True)) + r")\b")

UNITS = (r"respondents?|participants?|consumers?|customers?|students?|users?|households?|shoppers?|buyers?|"
         r"individuals|people|women|men|farmers|retailers|patients|investors|employees|adults|youths?|subjects|"
         r"samples?|millennials|parents|mothers|visitors|travell?ers|tourists|viewers|gamers|borrowers|merchants")
_N = [re.compile(rf"\b(\d{{1,3}}(?:,\d{{3}})+|\d{{2,6}})\s+(?:\w+[- ]?){{0,3}}?(?:{UNITS})\b", re.I),
      re.compile(r"\b[nN]\s*=\s*(\d{1,3}(?:,\d{3})+|\d{2,6})\b"),
      re.compile(r"\bsample (?:size )?of (?:about |around |nearly |over )?(\d{1,3}(?:,\d{3})+|\d{2,6})\b", re.I)]


def sample_size(text: str) -> int | None:
    """Largest stated sample (respondents, n = ...), ignoring years and implausible numbers."""
    best = None
    for rx in _N:
        for m in rx.finditer(text):
            n = int(m.group(1).replace(",", ""))
            if 1900 <= n <= 2100 and "," not in m.group(1):
                continue                                  # a year
            if 10 <= n <= 2_000_000 and (best is None or n > best):
                best = n
    return best


def profile(p: dict) -> dict:
    """{methods, groups, states, n} for one paper, from its title and abstract."""
    text = f'{p.get("title") or ""}. {(p.get("abstract") or "")[:4000]}'
    methods = [k for k, _, rx in _METHODS if rx.search(text)]
    groups = [k for k, _, rx in _GROUPS if rx.search(text)]
    states = []
    for m in _PLACE.finditer(text):
        s = m.group(1)
        s = CITIES.get(s, ALIAS.get(s, s))
        if s not in states:
            states.append(s)
    return {"methods": methods, "groups": groups, "states": states, "n": sample_size(text)}


METHOD_NAMES = {k: n for k, n, _ in METHODS}
GROUP_NAMES = {k: n for k, n, _ in GROUPS}


def region_of(state: str) -> str:
    return next((r for r, ss in REGION.items() if state in ss), "")


def summarise(papers: list[dict]) -> dict:
    """Evidence base of a set of papers: how many, which methods, sample sizes, where and whom."""
    profs = [(p, p.get("_ev") or profile(p)) for p in papers]
    methods, groups, states, regions = Counter(), Counter(), Counter(), Counter()
    ns = []
    for p, e in profs:
        methods.update(e["methods"])
        groups.update(e["groups"])
        states.update(e["states"])
        regions.update({region_of(s) for s in e["states"]} - {""})
        if e["n"]:
            ns.append(e["n"])
    years = Counter(str(p.get("year") or "") for p, _ in profs if p.get("year"))
    return {"papers": len(profs), "methods": methods, "groups": groups, "states": states, "regions": regions,
            "with_n": len(ns), "median_n": int(median(ns)) if ns else None, "total_n": sum(ns),
            "max_n": max(ns) if ns else None, "years": years,
            "quant": sum(1 for _, e in profs if {"survey", "sem", "regression", "factor", "tests"} & set(e["methods"])),
            "causal": methods.get("experiment", 0) + methods.get("conjoint", 0)}


def gaps(ev: dict) -> list[str]:
    """Plain statements of what the evidence base lacks (for researchers and for reading drivers with care)."""
    out = []
    if ev["papers"] == 0:
        return ["No Indian consumer study in the database yet: the whole product is open for research."]
    if ev["papers"] < 5:
        out.append(f"Only {ev['papers']} {'study' if ev['papers'] == 1 else 'studies'}: findings rest on very little evidence.")
    if ev["causal"] == 0:
        out.append("No experiment or choice study: what drives buying is correlation from surveys, not tested cause and effect.")
    if ev["methods"].get("qualitative", 0) == 0 and ev["papers"] >= 3:
        out.append("No interviews or focus groups: why buyers behave as they do has not been explored in their own words.")
    missing = [r for r in REGION if ev["regions"].get(r, 0) == 0]
    if ev["regions"] and missing:
        out.append("No study names a place in " + ", ".join(missing) + " India.")
    for g, label in [("rural", "rural buyers"), ("small_towns", "tier 2 and 3 towns")]:
        if ev["groups"].get(g, 0) == 0 and ev["papers"] >= 3:
            out.append(f"No study of {label}.")
    if ev["median_n"] is not None and ev["median_n"] < 200:
        out.append(f"Small samples: the typical study surveyed {ev['median_n']} people.")
    recent = sum(v for y, v in ev["years"].items() if y >= "2023")
    if ev["papers"] >= 5 and recent == 0:
        out.append("Nothing published since 2023: evidence may predate quick commerce and recent price changes.")
    return out
