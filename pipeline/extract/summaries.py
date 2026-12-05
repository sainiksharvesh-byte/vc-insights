"""A short investor briefing at the top of each product page, written by the free local model on GitHub.

The model sees only a numbered fact sheet built from the page's own data (deals, launches, entrants,
players, buying drivers, research and reader-interest trends) and writes 3-5 sentences, each citing the
facts it uses. Checks, without trusting the model:
- every sentence cites at least one real fact;
- every number in a sentence appears in the facts it cites;
- every name (capitalised word) appears in the facts it cites, the product or industry name;
- hype words are not allowed.
A failing sentence is dropped; a summary needs 2 surviving sentences to be shown.
Summaries are rewritten when their facts change, at most once a week.

  python -m pipeline.run summaries --shard 0 --of 4      # one GitHub job's share
  data/summaries/<topic>.json
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

from .. import filestore
from ..config import DATA_DIR

DIR = DATA_DIR / "summaries"
REWRITE_DAYS = 6
HYPE = re.compile(r"\b(boom\w*|explod\w*|explosive|skyrocket\w*|massive|huge|soar\w*|unprecedented|revolution\w*|"
                  r"game[- ]chang\w*|dominat\w*|crush\w*)\b", re.I)
ALLOW = {"india", "indian", "indians", "wikipedia", "vc", "vcs", "investors", "research", "news", "funding", "m&a",
         "ipo", "ipos", "the", "a", "an", "in", "over", "across", "while", "meanwhile", "however", "papers", "readers",
         "interest", "deals", "brands", "new", "headlines", "companies", "this", "these", "most", "recent", "series",
         "january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
         "november", "december", "english"}

SYSTEM = """You write a short briefing for a venture-capital investor about one product category in India.
Use ONLY the numbered facts given. Write 3 to 5 plain sentences covering, where the facts allow:
what is happening (deals, launches, new brands), who is most active, what drives buyers according to research,
and whether interest is rising or falling compared with other products.
Rules:
- After each sentence list the numbers of the facts it uses.
- Copy every name and number exactly from those facts. Never add a name, number, cause or forecast that is not in them.
- No hype words (booming, explosive, huge, soaring). No advice.
- If the facts are thin, say so plainly in one sentence."""

SCHEMA = {
    "type": "object",
    "properties": {"sentences": {"type": "array", "items": {
        "type": "object",
        "properties": {"text": {"type": "string"}, "facts": {"type": "array", "items": {"type": "integer"}}},
        "required": ["text", "facts"]}}},
    "required": ["sentences"],
}


def _d(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%b %Y")
    except ValueError:
        return iso[:7]


def fact_sheet(t: str, data, L, mom: dict) -> list[dict]:
    from ..collectors.news import EVENT_NAMES
    from ..drivers import drivers_for
    v = data.products[t]
    name = v["name"]
    facts: list[dict] = []

    def add(text, link=""):
        facts.append({"n": len(facts) + 1, "text": text, "link": link})

    s = mom.get(t, {})
    if s.get("interest") is not None:
        add(f"Readers of the English Wikipedia article '{s['article']}': {s['readers_12m']:,} in the last 12 months, "
            f"{s['interest']:+.0f}% vs the 12 months before; the median product changed {s['interest_median']:+.0f}%, "
            f"so {name} did {abs(s['interest_rel']):.0f} points {'better' if s['interest_rel'] >= 0 else 'worse'} than a typical product.",
            "#trends")
    papers = L.papers[t]
    if papers:
        y = datetime.now(timezone.utc).year
        recent = sum(1 for p in papers if (p.get("year") or 0) >= y - 2)
        txt = f"{len(papers)} research papers on Indian consumers of {name} are in the database; {recent} were published since {y - 2}."
        if s.get("research") is not None:
            txt += f" Research output on the topic changed {s['research']:+.0f}% in the last 3 years vs the 3 before."
        add(txt, "#research")
    drivers = drivers_for(papers)[:4]
    if drivers:
        add("Factors research findings name most often as drivers of buying: "
            + "; ".join(f"{d['name'].lower()} ({d['papers']} papers)" for d in drivers) + ".", "#buying")
    players = L.players(t, 6)
    if players:
        add("Companies named most often in business headlines in the last 12 months: "
            + ", ".join(f"{p['name']} ({p['n']})" for p in players) + ".", "#players")
    ents = L.entrants(t)[-6:]
    if ents:
        add("Brands the news calls new in the last 12 months: "
            + ", ".join(f"{e['name']} ({_d(e['article']['published'])})" for e in ents) + ".", "#entrants")
    for a in sorted(L.deals(t), key=lambda a: a["published"], reverse=True)[:5]:
        add(f"{EVENT_NAMES[a['event']]} headline, {_d(a['published'])}: \"{a['title']}\" ({a['source']}).", a["link"])
    q = (datetime.now(timezone.utc) - timedelta(days=92)).isoformat()
    for a in [a for a in L.articles.get(t, []) if a["event"] == "launch" and a["published"] >= q][:4]:
        add(f"Launch headline, {_d(a['published'])}: \"{a['title']}\" ({a['source']}).", a["link"])
    for a in [a for a in L.articles.get(t, []) if a["event"] == "regulation"][:2]:
        add(f"Regulation headline, {_d(a['published'])}: \"{a['title']}\" ({a['source']}).", a["link"])
    if s.get("deals") is not None:
        add(f"In the last 12 months the database holds {s['deals']} funding, M&A or IPO headlines and "
            f"{s['entrants']} new brands named for {name}.", "#entrants")
    return facts


def facts_hash(facts) -> str:
    return hashlib.sha1(json.dumps([f["text"] for f in facts]).encode()).hexdigest()[:12]


NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _num(x: str) -> str:
    return x.replace(",", "")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("’", "'").replace(",", "")).lower()


def verify(sentences: list[dict], facts: list[dict], extra_names: str) -> list[dict]:
    by_n = {f["n"]: f for f in facts}
    out = []
    for s in sentences:
        text = (s.get("text") or "").strip()
        cited = [n for n in dict.fromkeys(s.get("facts") or []) if n in by_n]
        if not text or not cited or HYPE.search(text):
            continue
        source = _norm(" ".join(by_n[n]["text"] for n in cited) + " " + extra_names)
        have = {_num(x) for x in NUM.findall(source)}
        if any(_num(x) not in have for x in NUM.findall(text)):
            continue
        words = re.findall(r"[A-Za-z][\w&'-]*", text)
        bad = [w for i, w in enumerate(words) if i and w[0].isupper()
               and w.lower() not in ALLOW and _norm(w).strip("'") not in source]
        if bad:
            continue
        out.append({"text": text, "facts": cited})
    return out


def load_all() -> dict[str, dict]:
    return {f.stem: filestore.read_json(f, {}) for f in DIR.glob("*.json")} if DIR.exists() else {}


def build_context():
    """Everything needed for fact sheets (the same data the website uses)."""
    from .. import momentum
    from ..config import DB_PATH
    from ..site.build import Data
    from ..site.research import Links
    data = Data(DB_PATH)
    L = Links(data)
    return data, L, momentum.compute(data, L)


def pending(data, L, mom, shard: int = 0, of: int = 1) -> list[tuple[str, list[dict]]]:
    have = load_all()
    week = (datetime.now(timezone.utc) - timedelta(days=REWRITE_DAYS)).isoformat()
    out = []
    for t in sorted(data.products):
        facts = fact_sheet(t, data, L, mom)
        if len(facts) < 3:
            continue
        old = have.get(t)
        if old and (old.get("facts_hash") == facts_hash(facts) or old.get("at", "") > week):
            continue
        out.append((t, facts))
    return [x for i, x in enumerate(out) if i % of == shard]


def run(llm, shard: int = 0, of: int = 1, time_budget_s: float | None = None) -> dict:
    import time
    start = time.monotonic()
    data, L, mom = build_context()
    todo = pending(data, L, mom, shard, of)
    done = kept = 0
    for t, facts in todo:
        if time_budget_s and time.monotonic() - start > time_budget_s:
            break
        v = data.products[t]
        ind = data.industries.get(v["industry"], {}).get("name", "")
        user = (f"Product: {v['name']} ({ind}, India)\nFacts:\n"
                + "\n".join(f"{f['n']}. {f['text']}" for f in facts))
        try:
            ans = llm.json_chat(SYSTEM, user, SCHEMA)
        except Exception as e:
            print(f"  {t}: {type(e).__name__}: {str(e)[:120]}", flush=True)
            continue
        good = verify(ans.get("sentences", []), facts, f"{v['name']} {' '.join(v['terms'])} {ind}")
        done += 1
        rec = {"id": t, "facts": facts, "facts_hash": facts_hash(facts), "sentences": good if len(good) >= 2 else [],
               "dropped": len(ans.get("sentences", [])) - len(good), "model": llm.model,
               "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        filestore.write_json(DIR / f"{t}.json", rec)
        kept += bool(rec["sentences"])
        print(f"  {t:<24} {len(good)} sentences kept, {rec['dropped']} dropped", flush=True)
    return {"topics": done, "with_summary": kept, "left": len(todo) - done}
