"""Merge database copies, and save the database to GitHub without losing anyone's work.

The database is one SQLite file in git. Several jobs write to it (the daily collector, one
extraction job per filing, UPI from a laptop). Git cannot merge two versions of a binary
file, so instead of `git pull` each job:

  1. keeps its own copy of the database,
  2. resets to the latest version on GitHub,
  3. merges its rows into that version (this module), and
  4. pushes, retrying from step 2 if someone else pushed in the meantime.

Merge rules:
- documents are matched by URL (ids can differ between copies);
- the copy with the newer model extraction wins that document's model-made facts and claims;
- other facts are upserted; runs are appended.

  python -m pipeline.dbmerge save "data: extract" [part.db ...]   # CI only
  python -m pipeline.dbmerge merge target.db source.db            # merge source into target
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .config import DB_PATH

STATUS_RANK = {"discovered": 0, "downloaded": 1, "failed": 2, "skipped": 3, "extracted": 4}
DOC_KEEP = {"id", "url", "first_seen", "local_path"}


def _meta(meta: str | None) -> dict:
    """documents.meta as a dict. Some rows hold the JSON text 'null', which loads as None."""
    try:
        m = json.loads(meta or "{}")
    except json.JSONDecodeError:
        return {}
    return m if isinstance(m, dict) else {}


def _llm_stamp(meta: str | None) -> str:
    m = _meta(meta)
    return max((m.get("extraction") or {}).get("at", ""), (m.get("industry_extraction") or {}).get("at", ""))


def _cols(conn, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def merge(target_path: str | Path, source_path: str | Path) -> dict:
    """Merge every row of `source` into `target` (in place)."""
    from . import db
    old = db.DB_PATH
    db.DB_PATH = Path(target_path)          # bring the target schema up to date first
    try:
        db.connect().close()
    finally:
        db.DB_PATH = old
    t = sqlite3.connect(target_path)
    t.row_factory = sqlite3.Row
    t.execute("ATTACH DATABASE ? AS src", (str(source_path),))
    stats = {"documents_new": 0, "documents_updated": 0, "facts": 0, "claims": 0, "runs": 0}
    tcols = _cols(t, "documents")
    scols = [c for c in (r[1] for r in t.execute("PRAGMA src.table_info(documents)")) if c in tcols]
    idmap: dict[int, int] = {}
    replace_llm: set[int] = set()

    for s in t.execute(f"SELECT {', '.join(scols)} FROM src.documents").fetchall():
        s = dict(s)
        row = t.execute("SELECT * FROM documents WHERE url=?", (s["url"],)).fetchone()
        if row is None:
            fields = [c for c in scols if c != "id"]
            cur = t.execute(f"INSERT INTO documents ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})",
                            [s[c] for c in fields])
            idmap[s["id"]] = cur.lastrowid
            replace_llm.add(cur.lastrowid)
            stats["documents_new"] += 1
            continue
        idmap[s["id"]] = row["id"]
        newer = _llm_stamp(s.get("meta")) > _llm_stamp(row["meta"])
        ahead = STATUS_RANK.get(s.get("status"), 0) > STATUS_RANK.get(row["status"], 0)
        if newer or ahead:      # the source has done more work on this document: take its fields
            fields = [c for c in scols if c not in DOC_KEEP and s[c] is not None]
            t.execute(f"UPDATE documents SET {', '.join(f'{c}=?' for c in fields)} WHERE id=?",
                      [s[c] for c in fields] + [row["id"]])
            stats["documents_updated"] += 1
            if newer:
                replace_llm.add(row["id"])
        else:                   # same or less progress: only fill gaps
            fields = [c for c in scols if c not in DOC_KEEP | {"last_seen"}]
            t.execute(f"UPDATE documents SET {', '.join(f'{c}=COALESCE({c}, ?)' for c in fields)}, "
                      f"last_seen=MAX(last_seen, ?) WHERE id=?",
                      [s[c] for c in fields] + [s["last_seen"], row["id"]])
        # Retry counter: keep the highest, so a filing that keeps failing stops being retried.
        tries = _meta(s.get("meta")).get("attempts", 0)
        cur_meta = _meta(t.execute("SELECT meta FROM documents WHERE id=?", (row["id"],)).fetchone()[0])
        if tries > cur_meta.get("attempts", 0):
            cur_meta["attempts"] = tries
            t.execute("UPDATE documents SET meta=? WHERE id=?", (json.dumps(cur_meta, ensure_ascii=False), row["id"]))

    for doc_id in replace_llm:
        t.execute("DELETE FROM facts WHERE document_id=? AND method LIKE 'llm:%'", (doc_id,))
        t.execute("DELETE FROM claims WHERE document_id=?", (doc_id,))

    fcols = [c for c in _cols(t, "facts") if c != "id"]
    sf = {r[1] for r in t.execute("PRAGMA src.table_info(facts)")}
    use = [c for c in fcols if c in sf]
    for f in t.execute(f"SELECT {', '.join(use)} FROM src.facts").fetchall():
        f = dict(f)
        doc = idmap.get(f["document_id"])
        if doc is None:
            continue
        if f["method"].startswith("llm:") and doc not in replace_llm:
            continue            # the target's model output for this document is as new or newer
        f["document_id"] = doc
        t.execute(f"INSERT INTO facts ({', '.join(use)}) VALUES ({', '.join('?' * len(use))}) "
                  f"ON CONFLICT(document_id, entity, metric, period) DO UPDATE SET "
                  f"value=excluded.value, unit=excluded.unit, raw=excluded.raw",
                  [f[c] for c in use])
        stats["facts"] += 1

    if t.execute("SELECT 1 FROM src.sqlite_master WHERE name='claims'").fetchone():
        ccols = [c for c in _cols(t, "claims") if c != "id"]
        for c in t.execute(f"SELECT {', '.join(ccols)} FROM src.claims").fetchall():
            c = dict(c)
            doc = idmap.get(c["document_id"])
            if doc is None or doc not in replace_llm:
                continue
            c["document_id"] = doc
            t.execute(f"INSERT OR IGNORE INTO claims ({', '.join(ccols)}) VALUES ({', '.join('?' * len(ccols))})",
                      [c[k] for k in ccols])
            stats["claims"] += 1

    # Research papers: per product, the copy with the newer search wins that product's papers.
    if t.execute("SELECT 1 FROM src.sqlite_master WHERE name='paper_searches'").fetchone():
        pcols = _cols(t, "papers")
        for s in t.execute("SELECT * FROM src.paper_searches").fetchall():
            cur = t.execute("SELECT fetched_at FROM paper_searches WHERE product_id=?", (s["product_id"],)).fetchone()
            if cur and cur[0] >= s["fetched_at"]:
                continue
            t.execute("DELETE FROM paper_products WHERE product_id=?", (s["product_id"],))
            t.execute(f"INSERT OR REPLACE INTO papers ({', '.join(pcols)}) SELECT {', '.join(pcols)} FROM src.papers "
                      "WHERE id IN (SELECT paper_id FROM src.paper_products WHERE product_id=?)", (s["product_id"],))
            t.execute("INSERT INTO paper_products (paper_id, product_id, rank) SELECT paper_id, product_id, rank "
                      "FROM src.paper_products WHERE product_id=?", (s["product_id"],))
            t.execute("INSERT OR REPLACE INTO paper_searches (product_id, query, found, kept, fetched_at) "
                      "VALUES (?, ?, ?, ?, ?)", tuple(s[k] for k in ("product_id", "query", "found", "kept", "fetched_at")))
            stats["paper_products"] = stats.get("paper_products", 0) + 1
        t.execute("DELETE FROM papers WHERE id NOT IN (SELECT paper_id FROM paper_products)")

    for r in t.execute("SELECT source_id, started_at, finished_at, ok, summary FROM src.runs").fetchall():
        if not t.execute("SELECT 1 FROM runs WHERE source_id=? AND started_at=?",
                         (r["source_id"], r["started_at"])).fetchone():
            t.execute("INSERT INTO runs (source_id, started_at, finished_at, ok, summary) VALUES (?,?,?,?,?)",
                      tuple(r))
            stats["runs"] += 1
    t.commit()
    t.execute("DETACH DATABASE src")
    t.close()
    return stats


def scrub(path: str | Path) -> None:
    """The repository is public: drop machine paths. PDFs are re-downloaded when needed."""
    c = sqlite3.connect(path)
    c.execute("UPDATE documents SET local_path=NULL, status=CASE WHEN status='downloaded' "
              "THEN 'discovered' ELSE status END WHERE local_path IS NOT NULL")
    c.commit()
    c.execute("VACUUM")
    c.close()


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], check=False, capture_output=True, text=True)


def save(message: str, parts: list[str], attempts: int = 6) -> int:
    """Commit the database and push, merging with whatever is on GitHub. CI only."""
    if os.environ.get("CI") != "true":
        print("save resets the working tree; it only runs on GitHub Actions (CI=true)")
        return 2
    keep = Path(tempfile.mkdtemp()) / "ours.db"
    shutil.copy(DB_PATH, keep)            # this job's own changes
    rel = DB_PATH.relative_to(Path.cwd()).as_posix()
    for attempt in range(1, attempts + 1):
        _git("fetch", "-q", "origin", "main")
        _git("reset", "-q", "--hard", "origin/main")
        for src in [str(keep), *parts]:
            print(f"merge {src}: {merge(DB_PATH, src)}")
        scrub(DB_PATH)
        _git("add", rel)
        if _git("diff", "--cached", "--quiet").returncode == 0:
            print("nothing new to save")
            return 0
        _git("commit", "-q", "-m", message)
        push = _git("push", "-q", "origin", "HEAD:main")
        if push.returncode == 0:
            print(f"saved on attempt {attempt}")
            return 0
        print(f"push rejected (someone saved first), retrying: {push.stderr.strip()[:200]}")
        time.sleep(5 * attempt)
    print("could not save after retries; the database is in this run's artifact")
    return 1


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "save":
        return save(argv[1], argv[2:])
    if len(argv) == 3 and argv[0] == "merge":
        print(merge(argv[1], argv[2]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
