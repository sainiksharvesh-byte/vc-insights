"""Command line entry point.

  python -m pipeline.run collect            # run every active collector
  python -m pipeline.run collect upi        # just one
  python -m pipeline.run collect sebi --download-pdfs
  python -m pipeline.run status             # what's in the database
  python -m pipeline.run download 25        # fetch one filing's PDF
  python -m pipeline.run extract 25         # pull facts out of it with the local model
  python -m pipeline.run facts 25           # show what was extracted
"""
from __future__ import annotations

import argparse
import json
import sys

from . import db
from .collectors import companies_wd, financials, interest, news, news_backfill, nse_list, papers, sebi_drhp, sharktank, shelf, theory_papers, upi, wiki_companies
from .http import Blocked, PoliteClient

COLLECTORS = {
    "upi": ("datagovin_upi_yearly", lambda conn, client, a: upi.run(conn, client)),
    "sebi": ("sebi_drhp", lambda conn, client, a: sebi_drhp.run(
        conn, client, download_pdfs=a.download_pdfs)),
    "papers": ("openalex", lambda conn, client, a: papers.run(conn, client, a)),
    "theory-papers": ("openalex", lambda conn, client, a: theory_papers.run(conn, client, a)),
    "news": ("google_news", lambda conn, client, a: news.run(conn, client, a)),
    "news-backfill": ("google_news", lambda conn, client, a: news_backfill.run(conn, client, a)),
    "companies": ("wikidata_companies", lambda conn, client, a: companies_wd.run(conn, client, a)),
    "nse": ("nse_equity_list", lambda conn, client, a: nse_list.run(conn, client, a)),
    "wiki-companies": ("wikipedia_companies", lambda conn, client, a: wiki_companies.run(conn, client, a)),
    "sharktank": ("wikipedia_sharktank", lambda conn, client, a: sharktank.run(conn, client, a)),
    "shelf": ("open_food_facts", lambda conn, client, a: shelf.run(conn, client, a)),
    "financials": ("google_news", lambda conn, client, a: financials.run(conn, client, a)),
    "interest": ("wikipedia_pageviews", lambda conn, client, a: interest.run(conn, client, a)),
}


def cmd_collect(args) -> int:
    names = args.names or list(COLLECTORS)
    conn, client, failed = db.connect(), PoliteClient(), 0
    for name in names:
        source_id, fn = COLLECTORS[name]
        run_id = conn.execute("INSERT INTO runs (source_id, started_at) VALUES (?, ?)",
                              (source_id, db.now())).lastrowid
        try:
            result, ok = fn(conn, client, args), True
        except Blocked as e:
            result, ok = [{"error": f"BLOCKED: {e}. Not retrying; treat this source as manual."}], False
        except Exception as e:
            result, ok = [{"error": f"{type(e).__name__}: {e}"}], False
        conn.execute("UPDATE runs SET finished_at=?, ok=?, summary=? WHERE id=?",
                     (db.now(), int(ok), json.dumps(result, ensure_ascii=False), run_id))
        conn.commit()
        failed += not ok
        print(f"\n[{name}] {'ok' if ok else 'FAILED'}")
        for part in result:
            print("  " + json.dumps(part, ensure_ascii=False))
    return 1 if failed else 0


def cmd_status(args) -> int:
    conn = db.connect()
    print("Sources:")
    for r in conn.execute("SELECT id, tier, access, status FROM sources ORDER BY status, id"):
        print(f"  {r['status']:<9} tier {r['tier']}  {r['access']:<7} {r['id']}")
    print("\nDocuments by source / type:")
    for r in conn.execute("SELECT source_id, doc_type, COUNT(*) n, SUM(file_url IS NOT NULL) pdfs "
                          "FROM documents GROUP BY 1, 2 ORDER BY 1, 3 DESC"):
        print(f"  {r['source_id']:<22} {r['doc_type'] or '-':<12} {r['n']:>4} docs  {r['pdfs'] or 0:>4} with PDF")
    print("\nFacts by entity / metric:")
    for r in conn.execute("SELECT entity, metric, unit, COUNT(*) n, MIN(period) a, MAX(period) b "
                          "FROM facts GROUP BY 1, 2, 3"):
        print(f"  {r['entity']:<8} {r['metric']:<20} {r['n']:>4} rows  {r['a']} .. {r['b']}  ({r['unit']})")
    tagged = conn.execute("SELECT company, doc_type, sector_hint, published_date FROM documents "
                          "WHERE source_id = 'sebi_drhp' AND sector_hint IS NOT NULL "
                          "ORDER BY published_date DESC LIMIT 15").fetchall()
    if tagged:
        print("\nRecent filings tagged fintech / d2c (keyword hint, not final):")
        for r in tagged:
            print(f"  {r['published_date']}  {r['sector_hint']:<12} {r['doc_type']:<10} {r['company']}")
    return 0


def cmd_download(args) -> int:
    from .collectors.sebi_drhp import download_document
    conn, client = db.connect(), PoliteClient()
    for doc_id in args.doc_ids:
        print(download_document(conn, client, doc_id))
    return 0


def cmd_extract(args) -> int:
    from .extract.drhp_facts import extract_document
    from .extract.llm import LLMUnavailable, LocalLLM
    conn = db.connect()
    ids = args.doc_ids or [r["id"] for r in conn.execute(
        "SELECT id FROM documents WHERE status='downloaded' AND source_id='sebi_drhp'")]
    if not ids:
        print("Nothing to extract. Download a filing first: python -m pipeline.run download <doc_id>")
        return 0
    llm = LocalLLM(args.model)
    try:
        llm.check()
    except LLMUnavailable as e:
        print(e)
        return 1
    for doc_id in ids:
        print(f"\n[extract] document {doc_id} with {llm.model}")
        stats = extract_document(conn, doc_id, llm, fresh=args.fresh)
        print("  " + json.dumps(stats, ensure_ascii=False))
    return 0


def cmd_extract_pending(args) -> int:
    """Work through filings not yet processed, within a time budget (for GitHub Actions).

    For each new DRHP: download -> quick sector check -> full extraction only if the
    sector is one we cover (config [extract].sectors). Others are marked 'skipped'.
    """
    import time

    from .collectors.sebi_drhp import download_document
    from .config import load_settings
    from .extract.drhp_facts import classify_document, extract_document
    from .extract.llm import LLMUnavailable, LocalLLM

    cfg = load_settings()["extract"]
    conn, client, llm = db.connect(), PoliteClient(), LocalLLM(args.model)
    try:
        llm.check()
    except LLMUnavailable as e:
        print(e)
        return 1
    types = cfg["doc_types"]
    rows = conn.execute(
        f"SELECT id, company, doc_type, sector FROM documents WHERE source_id='sebi_drhp' "
        f"AND file_url IS NOT NULL AND status IN ('discovered', 'downloaded') "
        f"AND doc_type IN ({','.join('?' * len(types))}) ORDER BY published_date DESC",
        types).fetchall()
    print(f"{len(rows)} filings waiting. Budget: {args.max_minutes} min.")
    deadline = time.monotonic() + args.max_minutes * 60
    done = {"classified": 0, "extracted": 0, "skipped": 0, "failed": 0}
    for row in rows:
        if time.monotonic() > deadline:
            print("Time budget used up; the rest waits for the next run.")
            break
        print(f"\n[{row['id']}] {row['company']} ({row['doc_type']})")
        try:
            download_document(conn, client, row["id"])
            sector = row["sector"] or classify_document(conn, row["id"], llm)
            done["classified"] += 1
            print(f"  sector = {sector}")
            if sector not in cfg["sectors"]:
                conn.execute("UPDATE documents SET status='skipped' WHERE id=?", (row["id"],))
                conn.commit()
                done["skipped"] += 1
                continue
            stats = extract_document(conn, row["id"], llm)
            print("  " + json.dumps(stats, ensure_ascii=False))
            done["extracted"] += 1
        except Blocked:
            raise
        except Exception as e:
            print(f"  FAILED: {type(e).__name__}: {e}")
            conn.execute("UPDATE documents SET status='failed' WHERE id=?", (row["id"],))
            conn.commit()
            done["failed"] += 1

    # Catch up: filings extracted before the industry passes existed.
    from .extract.industry import extract_industry
    sectors = cfg["sectors"]
    backlog = conn.execute(
        f"SELECT id, company FROM documents WHERE source_id='sebi_drhp' AND status='extracted' "
        f"AND industry IS NULL AND file_url IS NOT NULL AND sector IN ({','.join('?' * len(sectors))}) "
        f"ORDER BY published_date DESC", sectors).fetchall()
    for row in backlog:
        if time.monotonic() > deadline:
            break
        print(f"\n[{row['id']}] {row['company']}: industry passes (catch-up)")
        try:
            download_document(conn, client, row["id"])
            print("  " + json.dumps(extract_industry(conn, row["id"], llm), ensure_ascii=False))
            done["industry_catch_up"] = done.get("industry_catch_up", 0) + 1
        except Blocked:
            raise
        except Exception as e:
            print(f"  industry catch-up FAILED: {type(e).__name__}: {e}")
    print("\n" + json.dumps(done))
    return 0


MAX_ATTEMPTS = 3


def cmd_pending_ids(args) -> int:
    """Print a JSON list of document ids for the GitHub matrix (one job per filing)."""
    from .config import load_settings
    if args.doc_ids:
        print(json.dumps(args.doc_ids))
        return 0
    cfg = load_settings()["extract"]
    conn = db.connect()
    types, sectors = cfg["doc_types"], cfg["sectors"]
    rows = conn.execute(
        f"""SELECT id, status, meta FROM documents
            WHERE source_id='sebi_drhp' AND file_url IS NOT NULL
              AND doc_type IN ({','.join('?' * len(types))})
              AND (status IN ('discovered', 'downloaded', 'failed')
                   OR (status='extracted' AND industry IS NULL
                       AND sector IN ({','.join('?' * len(sectors))})))
            ORDER BY published_date DESC""", [*types, *sectors]).fetchall()
    ids = [r["id"] for r in rows
           if (json.loads(r["meta"] or "{}") or {}).get("attempts", 0) < MAX_ATTEMPTS][:args.limit]
    print(json.dumps(ids))
    return 0


def cmd_extract_one(args) -> int:
    """Everything for one filing, on its own GitHub server: download, classify, extract.

    --force extracts even outside our sectors (and re-extracts from scratch). A filing
    already extracted before the industry passes existed only gets those passes."""
    from .collectors.sebi_drhp import download_document
    from .config import load_settings
    from .extract.drhp_facts import classify_document, extract_document
    from .extract.industry import extract_industry
    from .extract.llm import LLMUnavailable, LocalLLM

    cfg = load_settings()["extract"]
    conn, client, llm = db.connect(), PoliteClient(), LocalLLM(args.model)
    try:
        llm.check()
    except LLMUnavailable as e:
        print(e)
        return 1
    row = conn.execute("SELECT * FROM documents WHERE id=?", (args.doc_id,)).fetchone()
    if row is None:
        print(f"No document {args.doc_id}")
        return 1
    meta = (json.loads(row["meta"] or "{}") or {})
    meta["attempts"] = meta.get("attempts", 0) + 1
    conn.execute("UPDATE documents SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), row["id"]))
    conn.commit()
    print(f"[{row['id']}] {row['company']} ({row['doc_type']}), attempt {meta['attempts']}")
    try:
        download_document(conn, client, row["id"])
        if row["status"] == "extracted" and row["industry"] is None and not args.force:
            print("  industry passes only (company metrics already extracted)")
            print("  " + json.dumps(extract_industry(conn, row["id"], llm), ensure_ascii=False))
            return 0
        sector = row["sector"] if (row["sector"] and not args.force) else classify_document(conn, row["id"], llm)
        print(f"  sector = {sector}")
        if sector not in cfg["sectors"] and not args.force:
            conn.execute("UPDATE documents SET status='skipped' WHERE id=?", (row["id"],))
            conn.commit()
            print("  skipped: outside our sectors")
            return 0
        stats = extract_document(conn, row["id"], llm, fresh=args.force)
        print("  " + json.dumps(stats, ensure_ascii=False))
        return 0
    except Blocked:
        raise
    except Exception as e:
        print(f"  FAILED: {type(e).__name__}: {e}")
        conn.execute("UPDATE documents SET status='failed' WHERE id=?", (row["id"],))
        conn.commit()
        return 1


def cmd_renormalise(args) -> int:
    """Re-clean stored model facts from their raw answers (no model needed): names, units, periods."""
    from .extract.drhp_facts import store_fact
    conn = db.connect()
    rows = conn.execute("SELECT f.*, d.company FROM facts f JOIN documents d ON d.id=f.document_id "
                        "WHERE f.method LIKE 'llm:%'" + (" AND f.document_id IN (%s)" % ",".join(
                            "?" * len(args.doc_ids)) if args.doc_ids else ""), args.doc_ids).fetchall()
    before = len(rows)
    docs = {r["document_id"] for r in rows}
    conn.executemany("DELETE FROM facts WHERE document_id=? AND method LIKE 'llm:%'", [(d,) for d in docs])
    for r in rows:
        raw = json.loads(r["raw"])
        f = {k: v for k, v in raw.items() if k not in ("check", "pass", "model_metric")}
        f["metric"] = raw.get("model_metric", raw["metric"])        # the model's own choice
        verified = (raw.get("check") or "verified").split(";")[0].strip()
        store_fact(conn, r["document_id"], r["page"], f, verified, r["company"] or "the company",
                   r["method"].split(":", 1)[1], raw.get("pass", "kpi"), subject_type=r["subject_type"])
    conn.commit()
    after = conn.execute("SELECT COUNT(*) FROM facts WHERE method LIKE 'llm:%'" + (
        " AND document_id IN (%s)" % ",".join("?" * len(args.doc_ids)) if args.doc_ids else ""),
        args.doc_ids).fetchone()[0]
    print(f"re-cleaned {before} facts in {len(docs)} documents -> {after} (duplicates merged)")
    return 0


def cmd_extract_industry(args) -> int:
    from .collectors.sebi_drhp import download_document
    from .extract.industry import extract_industry
    from .extract.llm import LLMUnavailable, LocalLLM
    conn, client, llm = db.connect(), PoliteClient(), LocalLLM(args.model)
    try:
        llm.check()
    except LLMUnavailable as e:
        print(e)
        return 1
    for doc_id in args.doc_ids:
        download_document(conn, client, doc_id)
        print(f"\n[industry] document {doc_id}")
        print("  " + json.dumps(extract_industry(conn, doc_id, llm), ensure_ascii=False))
    return 0


def cmd_facts(args) -> int:
    conn = db.connect()
    doc = conn.execute("SELECT company, sector, summary, industry, profile FROM documents WHERE id=?",
                       (args.doc_id,)).fetchone()
    if doc is None:
        print("No such document")
        return 1
    print(f"{doc['company']}  [{doc['sector'] or 'sector not set'} / {doc['industry'] or 'industry not set'}]")
    print(f"{doc['summary'] or ''}\n")
    if doc["profile"]:
        p = json.loads(doc["profile"])
        print(f"Business: {p.get('sub_segment')} | models: {', '.join(p.get('business_models', []))}")
        print(f"  {p.get('how_it_makes_money')}")
        print(f"  revenue: {'; '.join(p.get('revenue_streams', []))}")
        print(f"  channels: {'; '.join(p.get('sales_channels', []))}")
        print(f"  competitors named: {', '.join(p.get('competitors_named', [])) or '-'}\n")
    for stype in ("company", "peer", "market"):
        rows = conn.execute("SELECT entity, metric, value, unit, period, page, raw FROM facts "
                            "WHERE document_id=? AND subject_type=? ORDER BY entity, metric, period",
                            (args.doc_id, stype)).fetchall()
        if rows:
            print({"company": "Company numbers:", "peer": "Competitors:", "market": "Market:"}[stype])
        for r in rows:
            check = json.loads(r["raw"]).get("check", "") if r["raw"] else ""
            print(f"  p{r['page']:<4} {r['entity'][:32]:<32} {r['metric'][:34]:<34} "
                  f"{r['value']:>14,.2f} {r['unit']:<10} {r['period']:<16} {check}")
    claims = conn.execute("SELECT kind, subject, statement, page FROM claims WHERE document_id=? "
                          "ORDER BY kind, page", (args.doc_id,)).fetchall()
    if claims:
        print("Consumer behaviour and trends:")
    for c in claims:
        print(f"  p{c['page']:<4} [{c['kind']}] {c['subject']}: {c['statement']}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect", help="run collectors")
    c.add_argument("names", nargs="*", choices=list(COLLECTORS))
    c.add_argument("--products", help="papers/news/theory-papers/shelf only: comma-separated topic or theory ids (default: those due)")
    c.add_argument("--limit", type=int, default=None, help="papers/news/financials only: at most this many topics or searches")
    c.add_argument("--download-pdfs", action="store_true",
                   help="also download PDFs of SEBI filings tagged fintech/d2c")
    c.set_defaults(func=cmd_collect)
    s = sub.add_parser("status", help="summarise what's stored")
    s.set_defaults(func=cmd_status)
    d = sub.add_parser("download", help="download PDFs of given document ids")
    d.add_argument("doc_ids", nargs="+", type=int)
    d.set_defaults(func=cmd_download)
    e = sub.add_parser("extract", help="extract facts from downloaded filings with the local model")
    e.add_argument("doc_ids", nargs="*", type=int)
    e.add_argument("--model", help="override the model in config/settings.toml")
    e.add_argument("--fresh", action="store_true",
                   help="delete this document's earlier model-extracted facts first")
    e.set_defaults(func=cmd_extract)
    ep = sub.add_parser("extract-pending",
                        help="classify new filings and extract the ones in our sectors (for CI)")
    ep.add_argument("--max-minutes", type=float, default=300)
    ep.add_argument("--model", help="override the model in config/settings.toml")
    ep.set_defaults(func=cmd_extract_pending)
    pi = sub.add_parser("pending-ids", help="JSON list of filings to process (for the GitHub matrix)")
    pi.add_argument("doc_ids", nargs="*", type=int)
    pi.add_argument("--limit", type=int, default=15)
    pi.set_defaults(func=cmd_pending_ids)
    eo = sub.add_parser("extract-one", help="download, classify and extract one filing (one GitHub job)")
    eo.add_argument("doc_id", type=int)
    eo.add_argument("--force", action="store_true", help="extract even outside our sectors, from scratch")
    eo.add_argument("--model", help="override the model in config/settings.toml")
    eo.set_defaults(func=cmd_extract_one)
    rn = sub.add_parser("renormalise", help="re-clean stored model facts (names, units, periods)")
    rn.add_argument("doc_ids", nargs="*", type=int)
    rn.set_defaults(func=cmd_renormalise)
    ei = sub.add_parser("extract-industry",
                        help="run only the industry passes (profile, market, consumers, peers)")
    ei.add_argument("doc_ids", nargs="+", type=int)
    ei.add_argument("--model", help="override the model in config/settings.toml")
    ei.set_defaults(func=cmd_extract_industry)
    f = sub.add_parser("facts", help="show facts extracted from one document")
    f.add_argument("doc_id", type=int)
    f.set_defaults(func=cmd_facts)
    ns = sub.add_parser("news-shards", help="JSON list of shard numbers for the news-names matrix (for CI)")
    ns.add_argument("--per-shard", type=int, default=600)
    ns.add_argument("--max", type=int, default=15)
    ns.set_defaults(func=cmd_news_shards)
    nn = sub.add_parser("news-names", help="name companies/brands in business headlines with the local model")
    nn.add_argument("--shard", type=int, default=0)
    nn.add_argument("--of", type=int, default=1)
    nn.add_argument("--max-minutes", type=float, default=300)
    nn.add_argument("--model", help="override the model in config/settings.toml")
    nn.set_defaults(func=cmd_news_names)
    ss = sub.add_parser("summary-shards", help="JSON list of shards for the summaries matrix (for CI)")
    ss.add_argument("--per-shard", type=int, default=40)
    ss.add_argument("--max", type=int, default=10)
    ss.set_defaults(func=cmd_summary_shards)
    su = sub.add_parser("summaries", help="write checked investor briefings per product with the local model")
    su.add_argument("--shard", type=int, default=0)
    su.add_argument("--of", type=int, default=1)
    su.add_argument("--max-minutes", type=float, default=300)
    su.add_argument("--model", help="override the model in config/settings.toml")
    su.set_defaults(func=cmd_summaries)
    rt = sub.add_parser("retag-theories", help="tag stored papers again after the theory list changed (no network)")
    rt.set_defaults(func=cmd_retag)
    ts = sub.add_parser("theory-shards", help="JSON list of theory-id lists for the theory-papers matrix (for CI)")
    ts.add_argument("--jobs", type=int, default=12)
    ts.set_defaults(func=cmd_theory_shards)
    sf = sub.add_parser("fact-sheet", help="print the fact sheet a summary is written from (no model)")
    sf.add_argument("topic")
    sf.set_defaults(func=cmd_fact_sheet)
    args = p.parse_args(argv)
    return args.func(args)


def cmd_retag(args) -> int:
    from .collectors.papers import retag
    print(f"{retag()} papers tagged again")
    return 0


def cmd_theory_shards(args) -> int:
    from .collectors.theory_papers import shards
    print(json.dumps(shards(args.jobs)))
    return 0


def cmd_summary_shards(args) -> int:
    from .extract.summaries import build_context, pending
    n = len(pending(*build_context()))
    shards = min(args.max, -(-n // args.per_shard)) if n else 0
    print(json.dumps([[i, shards] for i in range(shards)]))
    return 0


def cmd_summaries(args) -> int:
    from .extract.llm import LLMUnavailable, LocalLLM
    from .extract.summaries import run
    llm = LocalLLM(args.model)
    try:
        llm.check()
    except LLMUnavailable as e:
        print(e)
        return 2
    print(json.dumps(run(llm, args.shard, args.of, args.max_minutes * 60)))
    return 0


def cmd_fact_sheet(args) -> int:
    from .extract.summaries import build_context, fact_sheet
    data, L, mom = build_context()
    for f in fact_sheet(args.topic, data, L, mom):
        print(f"{f['n']}. {f['text']}  [{f['link'][:60]}]")
    return 0


def cmd_news_shards(args) -> int:
    from .extract.news_names import pending
    n = len(pending())
    shards = min(args.max, -(-n // args.per_shard)) if n else 0
    print(json.dumps([[i, shards] for i in range(shards)]))
    return 0


def cmd_news_names(args) -> int:
    from .extract.llm import LLMUnavailable, LocalLLM
    from .extract.news_names import run
    llm = LocalLLM(args.model)
    try:
        llm.check()
    except LLMUnavailable as e:
        print(e)
        return 2
    print(json.dumps(run(llm, args.shard, args.of, args.max_minutes * 60)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
