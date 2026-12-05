"""Text-file storage for the fast-growing research data (papers, news, extracted names).

The SQLite database holds filings. Papers and news would make it grow by megabytes a day,
and git stores every version of a binary file in full. Text files that change a little
each day are stored as small deltas instead. Layout:

  data/research/papers/NN.jsonl        one paper per line, sharded by OpenAlex id
  data/research/topics/<topic>.json    per topic: the search, ranked paper ids, papers per year
  data/news/articles/YYYY-MM.jsonl     one headline per line (month of publication)
  data/news/names/YYYY-MM.jsonl        companies/brands named in a headline (model output, verified)
  data/news/state.json                 when each topic's news was last searched

Every record has an "id". Merging two copies (two jobs that ran at once) is a union by id;
see merge_tree().
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from .config import DATA_DIR

RESEARCH = DATA_DIR / "research"
NEWS = DATA_DIR / "news"
SHARDS = 32


# ----------------------------------------------------------------- JSONL helpers

def read_jsonl(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                out[r["id"]] = r
    return out


def _replace(tmp: Path, path: Path) -> None:
    """Atomic rename. On Windows, OneDrive or a virus scanner can hold the target for a moment."""
    for i in range(20):
        try:
            return tmp.replace(path)
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.5)


def write_jsonl(path: Path, records: dict[str, dict], sort_key=None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = sorted(records.values(), key=sort_key or (lambda r: r["id"]))
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    _replace(tmp, path)


def read_json(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    _replace(tmp, path)


# ----------------------------------------------------------------- papers

def paper_shard(paper_id: str) -> Path:
    digits = "".join(ch for ch in paper_id if ch.isdigit()) or "0"
    return RESEARCH / "papers" / f"{int(digits) % SHARDS:02d}.jsonl"


def load_papers() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in sorted((RESEARCH / "papers").glob("*.jsonl")):
        out.update(read_jsonl(f))
    return out


def save_papers(papers: list[dict]) -> None:
    """Add or update papers (by id)."""
    by_shard: dict[Path, list[dict]] = {}
    for p in papers:
        by_shard.setdefault(paper_shard(p["id"]), []).append(p)
    for path, ps in by_shard.items():
        cur = read_jsonl(path)
        for p in ps:
            cur[p["id"]] = p
        write_jsonl(path, cur)


def topic_file(topic: str) -> Path:
    return RESEARCH / "topics" / f"{topic}.json"


def load_topic(topic: str) -> dict | None:
    return read_json(topic_file(topic))


def load_topics() -> dict[str, dict]:
    return {f.stem: read_json(f) for f in sorted((RESEARCH / "topics").glob("*.json"))}


# ----------------------------------------------------------------- news

def month_of(iso: str) -> str:
    return (iso or "0000-00")[:7]


def load_articles(months: list[str] | None = None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in sorted((NEWS / "articles").glob("*.jsonl")):
        if months is None or f.stem in months:
            out.update(read_jsonl(f))
    return out


def save_articles(articles: list[dict]) -> tuple[int, int]:
    """Add headlines; an existing headline gains the new topics. Returns (new, updated)."""
    by_month: dict[str, list[dict]] = {}
    for a in articles:
        by_month.setdefault(month_of(a["published"]), []).append(a)
    new = upd = 0
    for m, items in by_month.items():
        path = NEWS / "articles" / f"{m}.jsonl"
        cur = read_jsonl(path)
        for a in items:
            old = cur.get(a["id"])
            if old is None:
                cur[a["id"]] = a
                new += 1
            else:
                topics = sorted(set(old["topics"]) | set(a["topics"]))
                if topics != old["topics"]:
                    old["topics"] = topics
                    upd += 1
        write_jsonl(path, cur, sort_key=lambda r: (r["published"], r["id"]))
    return new, upd


def load_names() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in sorted((NEWS / "names").glob("*.jsonl")):
        out.update(read_jsonl(f))
    return out


def save_names(records: list[dict]) -> None:
    by_month: dict[str, list[dict]] = {}
    for r in records:
        by_month.setdefault(month_of(r["published"]), []).append(r)
    for m, items in by_month.items():
        path = NEWS / "names" / f"{m}.jsonl"
        cur = read_jsonl(path)
        for r in items:
            cur[r["id"]] = r
        write_jsonl(path, cur)


# ----------------------------------------------------------------- merging two copies

def _merge_records(ours: dict, theirs: dict) -> dict:
    """Union by id. For the same id, keep the newer record (by 'fetched_at'/'at'), and union
    the 'topics' lists of headlines."""
    out = dict(theirs)
    for k, r in ours.items():
        t = out.get(k)
        if t is None:
            out[k] = r
            continue
        stamp = lambda x: x.get("fetched_at") or x.get("at") or ""
        best = dict(r if stamp(r) >= stamp(t) else t)
        if "topics" in r or "topics" in t:
            best["topics"] = sorted(set(r.get("topics", [])) | set(t.get("topics", [])))
        out[k] = best
    return out


def merge_file(ours: Path, theirs: Path) -> None:
    """Merge our copy of a data file into theirs (in place)."""
    if not theirs.exists():
        theirs.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ours, theirs)
        return
    if ours.suffix == ".jsonl":
        sort = (lambda r: (r.get("published", ""), r["id"])) if "articles" in ours.parts else None
        write_jsonl(theirs, _merge_records(read_jsonl(ours), read_jsonl(theirs)), sort_key=sort)
    elif ours.name == "state.json":
        a, b = read_json(ours, {}), read_json(theirs, {})
        write_json(theirs, {k: max(a.get(k, ""), b.get(k, "")) for k in set(a) | set(b)})
    else:                                    # topic, interest and summary files: the newer one wins
        a, b = read_json(ours, {}), read_json(theirs, {})
        stamp = lambda x: x.get("fetched_at") or x.get("at") or ""
        if stamp(a) >= stamp(b):
            write_json(theirs, a)


def merge_tree(ours_root: Path, theirs_root: Path) -> int:
    """Merge every data file under ours_root into the same path under theirs_root."""
    n = 0
    for f in ours_root.rglob("*"):
        if f.is_file() and f.suffix in (".jsonl", ".json"):
            merge_file(f, theirs_root / f.relative_to(ours_root))
            n += 1
    return n
