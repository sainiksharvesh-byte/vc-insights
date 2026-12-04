"""Who is each business headline about? Companies and brands named in news headlines.

Runs the local model (on GitHub, never the laptop) over headlines whose event type is
business (funding, M&A, IPO, launch, results, partnership, marketing). For each headline the
model lists the companies/brands it names, which one is acting (the subject), the parent
company when the headline gives it, and whether the brand is new (launched in this headline,
or described as a startup / raising an early round).

Checks, without trusting the model:
- every name (and parent) must appear in the headline itself, or it is dropped;
- generic words (India, government, consumers, brand …) are dropped.

  python -m pipeline.run news-names --shard 0 --of 4      # one GitHub job's share
"""
from __future__ import annotations

import re
import unicodedata

from .. import filestore
from ..collectors.news import event_type

NAMED_EVENTS = {"funding", "acquisition", "ipo", "launch", "financials", "partnership", "marketing"}
BATCH = 20
GENERIC = {"india", "indian", "government", "govt", "centre", "consumers", "consumer", "brand", "brands", "startup",
           "startups", "company", "companies", "market", "d2c", "fmcg", "ceo", "cmo", "founder", "investors", "rbi",
           "sebi", "cci", "fssai", "gst", "shark tank india", "q1", "q2", "q3", "q4", "fy26", "fy27", "us", "uk"}

SYSTEM = """You read Indian business news headlines and list the companies and brands each one names.
Rules:
- Copy each name exactly as written in the headline. Never add a name that is not in the headline.
- People, places, government bodies and regulators are not companies; leave them out.
- role "subject" = the company or brand doing the action (raising, launching, acquiring, reporting);
  role "other" = any other company or brand named (an investor, an acquisition target, a partner).
- parent: the company that owns the brand, only if the headline itself says so; else "".
- new: true only if the headline says the brand or company is newly launched, is a startup,
  or is raising a seed, pre-seed, angel or Series A round; else false.
Answer for every headline number given."""

SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "n": {"type": "integer"},
            "names": {"type": "array", "items": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "role": {"type": "string", "enum": ["subject", "other"]},
                               "parent": {"type": "string"}, "new": {"type": "boolean"}},
                "required": ["name", "role", "parent", "new"]}}},
        "required": ["n", "names"]}}},
    "required": ["items"],
}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip().lower()


def in_headline(name: str, title: str) -> bool:
    n = _norm(name)
    return bool(n) and n not in GENERIC and len(n) > 1 and n in _norm(title)


def verify(names: list[dict], title: str) -> list[dict]:
    out, seen = [], set()
    for x in names:
        name = (x.get("name") or "").strip().strip("'\"")
        if not in_headline(name, title) or _norm(name) in seen:
            continue
        seen.add(_norm(name))
        parent = (x.get("parent") or "").strip()
        out.append({"name": name, "role": x.get("role", "other"),
                    "parent": parent if parent and in_headline(parent, title) and _norm(parent) != _norm(name) else "",
                    "new": bool(x.get("new"))})
    return out


def pending(shard: int = 0, of: int = 1) -> list[dict]:
    done = filestore.load_names()
    todo = [a for a in filestore.load_articles().values()
            if a["id"] not in done and event_type(a["title"]) in NAMED_EVENTS]
    todo.sort(key=lambda a: a["published"], reverse=True)          # newest first
    return [a for i, a in enumerate(todo) if i % of == shard]


def run(llm, shard: int = 0, of: int = 1, time_budget_s: float | None = None) -> dict:
    import time
    start, todo = time.monotonic(), pending(shard, of)
    done = kept = 0
    for i in range(0, len(todo), BATCH):
        if time_budget_s and time.monotonic() - start > time_budget_s:
            break
        batch = todo[i:i + BATCH]
        user = "\n".join(f"{n}. {a['title']}" for n, a in enumerate(batch, 1))
        try:
            ans = llm.json_chat(SYSTEM, user, SCHEMA)
        except Exception as e:                       # one bad batch must not stop the rest
            print(f"  batch {i // BATCH}: {type(e).__name__}: {str(e)[:120]}", flush=True)
            continue
        by_n = {it.get("n"): it.get("names", []) for it in ans.get("items", [])}
        records = []
        for n, a in enumerate(batch, 1):
            names = verify(by_n.get(n, []), a["title"])
            kept += len(names)
            records.append({"id": a["id"], "published": a["published"], "names": names,
                            "model": llm.model, "at": filestore_now()})
        filestore.save_names(records)
        done += len(batch)
        print(f"  {done}/{len(todo)} headlines, {kept} names kept", flush=True)
    return {"headlines": done, "names": kept, "left": len(todo) - done}


def filestore_now() -> str:
    from ..db import now
    return now()
