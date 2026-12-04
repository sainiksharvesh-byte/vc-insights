import json
import shutil
import tempfile
import unittest
from pathlib import Path

import pipeline.db as db
from pipeline.dbmerge import merge


def make_db(path: Path):
    old = db.DB_PATH
    db.DB_PATH = path
    try:
        return db.connect()
    finally:
        db.DB_PATH = old


def add_doc(conn, url, **kw):
    doc_id, _ = db.upsert_document(conn, source_id="sebi_drhp", url=url, **kw)
    conn.commit()
    return doc_id


class Merge(unittest.TestCase):
    """Today's failure: collect saved while an extraction ran on an older copy."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        base = make_db(self.dir / "base.db")
        self.coke = add_doc(base, "u/coke", company="Hindustan Coca-Cola", status="discovered")
        base.close()
        shutil.copy(self.dir / "base.db", self.dir / "github.db")     # what collect saved
        shutil.copy(self.dir / "base.db", self.dir / "extract.db")    # what extraction worked on

        gh = make_db(self.dir / "github.db")                          # collect found a new filing
        add_doc(gh, "u/new", company="New Filing Ltd", status="discovered")
        gh.close()

        ex = make_db(self.dir / "extract.db")                         # extraction did Coca-Cola
        ex.execute("UPDATE documents SET status='extracted', sector='consumer_brand', industry='food_beverage', "
                   "meta=? WHERE id=?", (json.dumps({"extraction": {"at": "2026-12-04T10:00:00"}}), self.coke))
        db.upsert_fact(ex, document_id=self.coke, entity="Hindustan Coca-Cola", metric="revenue_from_operations",
                       value=14000, unit="INR crore", period="FY2025-26", period_type="fiscal_year",
                       method="llm:qwen", page="114")
        db.upsert_claim(ex, document_id=self.coke, industry="food_beverage", subject="Indian consumers",
                        kind="trend", statement="Cola demand rises in summer.", quote="q", page="150",
                        method="llm:qwen", check_result="quote verified")
        ex.commit()
        ex.close()

    def test_both_sides_kept(self):
        merge(self.dir / "github.db", self.dir / "extract.db")
        c = make_db(self.dir / "github.db")
        self.assertEqual(c.execute("SELECT COUNT(*) FROM documents").fetchone()[0], 2)
        doc = c.execute("SELECT status, industry FROM documents WHERE url='u/coke'").fetchone()
        self.assertEqual(tuple(doc), ("extracted", "food_beverage"))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM facts").fetchone()[0], 1)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 1)

    def test_null_meta_does_not_crash(self):
        # the first save failed on rows whose meta is the JSON text 'null'
        gh = make_db(self.dir / "github.db")
        gh.execute("UPDATE documents SET meta='null'")
        gh.commit()
        gh.close()
        merge(self.dir / "github.db", self.dir / "extract.db")
        c = make_db(self.dir / "github.db")
        self.assertEqual(c.execute("SELECT status FROM documents WHERE url='u/coke'").fetchone()[0], "extracted")

    def test_merge_twice_changes_nothing(self):
        merge(self.dir / "github.db", self.dir / "extract.db")
        merge(self.dir / "github.db", self.dir / "extract.db")
        c = make_db(self.dir / "github.db")
        self.assertEqual(c.execute("SELECT COUNT(*) FROM facts").fetchone()[0], 1)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 1)

    def test_older_copy_does_not_undo_extraction(self):
        merge(self.dir / "github.db", self.dir / "extract.db")
        merge(self.dir / "github.db", self.dir / "base.db")         # a stale copy arrives later
        c = make_db(self.dir / "github.db")
        self.assertEqual(c.execute("SELECT status FROM documents WHERE url='u/coke'").fetchone()[0], "extracted")
        self.assertEqual(c.execute("SELECT COUNT(*) FROM facts").fetchone()[0], 1)

    def test_newer_extraction_replaces_old_facts(self):
        merge(self.dir / "github.db", self.dir / "extract.db")
        ex = make_db(self.dir / "extract.db")                        # re-extracted fresh: one fact gone
        ex.execute("DELETE FROM facts")
        db.upsert_fact(ex, document_id=self.coke, entity="Hindustan Coca-Cola", metric="ebitda",
                       value=2000, unit="INR crore", period="FY2025-26", period_type="fiscal_year",
                       method="llm:qwen", page="115")
        ex.execute("UPDATE documents SET meta=? WHERE id=?",
                   (json.dumps({"extraction": {"at": "2026-12-05T10:00:00"}}), self.coke))
        ex.commit()
        ex.close()
        merge(self.dir / "github.db", self.dir / "extract.db")
        c = make_db(self.dir / "github.db")
        self.assertEqual([r[0] for r in c.execute("SELECT metric FROM facts")], ["ebitda"])


if __name__ == "__main__":
    unittest.main()
