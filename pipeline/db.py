"""SQLite storage for the five core objects: Source, Document, Fact, Entity, Insight.

Every Insight points to Facts, every Fact to a Document (and page), every Document
to a Source. That chain is what lets a reader check any number we show.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from .config import DB_PATH, load_sources

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    tier        INTEGER NOT NULL,          -- 1 = most trusted
    sectors     TEXT NOT NULL,             -- JSON list
    access      TEXT NOT NULL,             -- api | scrape | manual
    url         TEXT,
    cadence     TEXT,
    status      TEXT NOT NULL,             -- active | planned | excluded
    notes       TEXT
);

CREATE TABLE IF NOT EXISTS documents (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id       TEXT NOT NULL REFERENCES sources(id),
    url             TEXT NOT NULL UNIQUE,  -- landing page or API resource
    file_url        TEXT,                  -- direct PDF/XLSX link, if any
    title           TEXT,
    doc_type        TEXT,                  -- e.g. DRHP, UDRHP, RHP, ADDENDUM, DATASET
    company         TEXT,
    sector_hint     TEXT,                  -- first-pass tag; LLM step refines it
    published_date  TEXT,                  -- ISO date
    local_path      TEXT,
    status          TEXT NOT NULL DEFAULT 'discovered',  -- discovered | downloaded | extracted
    meta            TEXT,                  -- JSON
    first_seen      TEXT NOT NULL,
    last_seen       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS facts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id   INTEGER NOT NULL REFERENCES documents(id),
    entity        TEXT NOT NULL,           -- e.g. 'UPI', 'Razorpay Software Limited'
    metric        TEXT NOT NULL,           -- e.g. 'transaction_volume'
    value         REAL NOT NULL,
    unit          TEXT NOT NULL,           -- e.g. 'million transactions', 'INR crore'
    period        TEXT NOT NULL,           -- e.g. 'FY2022-23', '2023-04'
    period_type   TEXT NOT NULL,           -- fiscal_year | month | quarter | point
    geography     TEXT NOT NULL DEFAULT 'IN',
    page          TEXT,                    -- page / table reference inside the document
    method        TEXT NOT NULL,           -- api | parser | llm | manual
    raw           TEXT,                    -- original row/snippet, for audit
    created_at    TEXT NOT NULL,
    UNIQUE (document_id, entity, metric, period)
);

CREATE TABLE IF NOT EXISTS entities (
    id      TEXT PRIMARY KEY,              -- slug
    kind    TEXT NOT NULL,                 -- company | sector | metric | product
    name    TEXT NOT NULL,
    meta    TEXT
);

CREATE TABLE IF NOT EXISTS insights (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    sector          TEXT NOT NULL,
    headline        TEXT NOT NULL,
    so_what         TEXT,                  -- why it matters to an investor
    confidence      TEXT,                  -- high | medium | low
    fact_ids        TEXT NOT NULL,         -- JSON list of supporting fact ids
    counter_fact_ids TEXT,                 -- JSON list of contradicting fact ids
    created_at      TEXT NOT NULL
);

-- Written statements (not single numbers): consumer behaviour, trends, growth drivers.
-- Each keeps the exact sentence it came from, checked against the page.
CREATE TABLE IF NOT EXISTS claims (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id   INTEGER NOT NULL REFERENCES documents(id),
    industry      TEXT,                    -- id from config/industries.toml
    subject       TEXT NOT NULL,           -- market / segment / consumer group it is about
    kind          TEXT NOT NULL,           -- consumer_behaviour | trend | growth_driver | ...
    statement     TEXT NOT NULL,           -- one plain sentence
    quote         TEXT NOT NULL,           -- exact text from the page
    page          TEXT,
    method        TEXT NOT NULL,
    check_result  TEXT,
    created_at    TEXT NOT NULL,
    UNIQUE (document_id, page, statement)
);

-- Research papers (OpenAlex), linked to products from config/products.toml.
-- findings = sentences copied word for word from the abstract; theories = ids from
-- config/theories.toml whose name appears in the abstract.
CREATE TABLE IF NOT EXISTS papers (
    id          TEXT PRIMARY KEY,          -- OpenAlex work id, e.g. W4220000000
    doi         TEXT,
    title       TEXT NOT NULL,
    year        INTEGER,
    venue       TEXT,
    authors     TEXT,                      -- JSON list (first few)
    cited_by    INTEGER,
    abstract    TEXT,
    oa_url      TEXT,                      -- free full text, if any
    findings    TEXT,                      -- JSON list of sentences from the abstract
    theories    TEXT,                      -- JSON list of theory ids
    fetched_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_products (
    paper_id    TEXT NOT NULL REFERENCES papers(id),
    product_id  TEXT NOT NULL,
    rank        INTEGER,                   -- 1 = most relevant for this product
    PRIMARY KEY (paper_id, product_id)
);

-- One row per product: when its papers were last searched (the collector refreshes the oldest).
CREATE TABLE IF NOT EXISTS paper_searches (
    product_id  TEXT PRIMARY KEY,
    query       TEXT NOT NULL,
    found       INTEGER,                   -- matches OpenAlex reported
    kept        INTEGER,
    fetched_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id   TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    ok          INTEGER,
    summary     TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    sync_sources(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after the first version of the schema."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(documents)")}
    # set by the LLM step; sector_hint stays the keyword guess. profile = business model JSON.
    for name in ("sector", "summary", "industry", "profile"):
        if name not in cols:
            conn.execute(f"ALTER TABLE documents ADD COLUMN {name} TEXT")
    fcols = {r["name"] for r in conn.execute("PRAGMA table_info(facts)")}
    if "subject_type" not in fcols:   # company (the filer) | peer (a competitor) | market
        conn.execute("ALTER TABLE facts ADD COLUMN subject_type TEXT NOT NULL DEFAULT 'company'")
    conn.commit()


def sync_sources(conn: sqlite3.Connection) -> None:
    """Mirror config/sources.toml into the sources table."""
    for s in load_sources():
        conn.execute(
            """INSERT INTO sources (id, name, tier, sectors, access, url, cadence, status, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 name=excluded.name, tier=excluded.tier, sectors=excluded.sectors,
                 access=excluded.access, url=excluded.url, cadence=excluded.cadence,
                 status=excluded.status, notes=excluded.notes""",
            (s["id"], s["name"], s["tier"], json.dumps(s.get("sectors", [])), s["access"],
             s.get("url"), s.get("cadence"), s["status"], s.get("notes")),
        )
    conn.commit()


def upsert_document(conn: sqlite3.Connection, *, source_id: str, url: str, **fields) -> tuple[int, bool]:
    """Insert a document or refresh last_seen. Returns (id, is_new)."""
    row = conn.execute("SELECT id FROM documents WHERE url = ?", (url,)).fetchone()
    ts = now()
    if "meta" in fields and fields["meta"] is None:
        del fields["meta"]                   # never store the JSON text 'null'
    if "meta" in fields and not isinstance(fields["meta"], str):
        fields["meta"] = json.dumps(fields["meta"], ensure_ascii=False)
    if row:
        sets = ", ".join(f"{k} = COALESCE(?, {k})" for k in fields)
        conn.execute(f"UPDATE documents SET {sets}{', ' if sets else ''}last_seen = ? WHERE id = ?",
                     (*fields.values(), ts, row["id"]))
        return row["id"], False
    cols = ["source_id", "url", *fields, "first_seen", "last_seen"]
    vals = [source_id, url, *fields.values(), ts, ts]
    cur = conn.execute(f"INSERT INTO documents ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
    return cur.lastrowid, True


def upsert_fact(conn: sqlite3.Connection, *, document_id: int, entity: str, metric: str, value: float,
                unit: str, period: str, period_type: str, method: str, geography: str = "IN",
                page: str | None = None, raw: dict | str | None = None,
                subject_type: str = "company") -> bool:
    """Insert or update one fact. Returns True if the value is new or changed."""
    raw_s = raw if isinstance(raw, str) or raw is None else json.dumps(raw, ensure_ascii=False)
    old = conn.execute(
        "SELECT value FROM facts WHERE document_id=? AND entity=? AND metric=? AND period=?",
        (document_id, entity, metric, period)).fetchone()
    conn.execute(
        """INSERT INTO facts (document_id, entity, metric, value, unit, period, period_type,
                              geography, page, method, raw, created_at, subject_type)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(document_id, entity, metric, period) DO UPDATE SET
             value=excluded.value, unit=excluded.unit, raw=excluded.raw,
             subject_type=excluded.subject_type""",
        (document_id, entity, metric, value, unit, period, period_type, geography, page, method,
         raw_s, now(), subject_type))
    return old is None or old["value"] != value


def upsert_claim(conn: sqlite3.Connection, *, document_id: int, industry: str | None, subject: str,
                 kind: str, statement: str, quote: str, page: str, method: str,
                 check_result: str) -> bool:
    """Insert one written statement. Returns True if it is new."""
    cur = conn.execute(
        """INSERT OR IGNORE INTO claims (document_id, industry, subject, kind, statement, quote, page,
                                         method, check_result, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (document_id, industry, subject, kind, statement, quote, page, method, check_result, now()))
    return cur.rowcount > 0
