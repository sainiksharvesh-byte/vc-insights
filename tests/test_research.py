import json
import shutil
import tempfile
import unittest
from pathlib import Path

import pipeline.db as db
from pipeline.collectors.papers import key_findings, rebuild_abstract, relevant, store
from pipeline.config import load_industries, load_products, load_theories
from pipeline.dbmerge import merge
from pipeline.products import mentions, products_in, search_query, theories_in


class Taxonomy(unittest.TestCase):
    def test_every_product_has_a_known_industry(self):
        inds = load_industries()
        for pid, p in load_products().items():
            self.assertIn(p["industry"], inds, pid)
            self.assertTrue(p["terms"], pid)

    def test_theory_patterns_compile_and_have_text(self):
        for tid, t in load_theories().items():
            self.assertTrue(t["idea"] and t["so_what"] and t["patterns"], tid)

    def test_matching(self):
        self.assertTrue(mentions("Adoption of UPI among students", "upi"))
        self.assertFalse(mentions("they sip tea", "mutual_funds"))          # SIP must be capitals
        self.assertTrue(mentions("monthly SIP inflows", "mutual_funds"))
        self.assertTrue(mentions("India Key Select States Juices market", "juices_water"))
        self.assertEqual(products_in("Indian beer industry", "alcoholic_beverages"), ["beer"])
        self.assertIn("utaut", theories_in("we extend UTAUT2 with trust"))

    def test_query_has_no_commas(self):        # commas separate OpenAlex filters
        for pid, p in load_products().items():
            self.assertNotIn(",", search_query(p, "d2c"), pid)


class Papers(unittest.TestCase):
    def test_rebuild_abstract(self):
        inv = {"Trust": [0], "drives": [1], "adoption.": [2]}
        self.assertEqual(rebuild_abstract(inv), "Trust drives adoption.")

    def test_findings_are_unchanged_sentences(self):
        a = ("This study examines UPI use among Indian students. A survey of 400 users was run. "
             "The results show that trust and habit significantly predict continued use. "
             "Implications for banks are discussed.")
        f = key_findings(a)
        self.assertEqual(f, ["The results show that trust and habit significantly predict continued use."])
        for s in f:
            self.assertIn(s, a)

    def test_structured_abstract_uses_findings_part(self):
        a = ("Purpose This paper studies skincare buyers in India. Design/methodology/approach A survey. "
             "Findings Price matters less than ingredients. Young buyers trust reviews. "
             "Originality/value First study of its kind.")
        self.assertEqual(key_findings(a), ["Price matters less than ingredients.", "Young buyers trust reviews."])

    def test_results_word_inside_prose_is_not_a_heading(self):
        a = ("We surveyed consumers in India about edible oil. Results of this study have implications "
             "for brands. Consumers preferred branded oil because of purity.")
        for s in key_findings(a):
            self.assertIn(s, a)
            self.assertFalse(s.startswith("of this"))

    def test_relevance(self):
        good = ("The Indian beer dichotomy: risk and benefit perception and consumer behavior",
                "We survey beer consumers in India. Consumers weigh risks. Purchase intention follows attitude.")
        chem = ("Characterization of non-alcoholic beers in Finland and China",
                "Lager, India pale ale and pilsner beers were tested with panels of consumers and users.")
        self.assertTrue(relevant(*good, "beer"))
        self.assertFalse(relevant(*chem, "beer"))      # India only as a beer style


def make_db(path: Path):
    old = db.DB_PATH
    db.DB_PATH = path
    try:
        return db.connect()
    finally:
        db.DB_PATH = old


def paper(pid, title):
    return {"id": pid, "doi": None, "title": title, "year": 2024, "venue": "J", "authors": ["A"], "cited_by": 1,
            "abstract": "x" * 300, "oa_url": None, "findings": [], "theories": []}


class MergePapers(unittest.TestCase):
    def test_newer_search_wins_per_product(self):
        d = Path(tempfile.mkdtemp())
        a = make_db(d / "a.db")
        store(a, "beer", "q", 10, [paper("W1", "old beer paper")])
        a.close()
        shutil.copy(d / "a.db", d / "b.db")
        b = make_db(d / "b.db")
        b.execute("UPDATE paper_searches SET fetched_at='2999-01-01'")      # b searched beer later
        b.execute("DELETE FROM paper_products")
        b.execute("INSERT INTO papers (id, title, fetched_at) VALUES ('W2', 'new beer paper', '2999-01-01')")
        b.execute("INSERT INTO paper_products VALUES ('W2', 'beer', 1)")
        b.commit()
        b.close()
        merge(d / "a.db", d / "b.db")
        a = make_db(d / "a.db")
        self.assertEqual([r[0] for r in a.execute("SELECT paper_id FROM paper_products")], ["W2"])
        self.assertEqual(a.execute("SELECT COUNT(*) FROM papers").fetchone()[0], 1)    # W1 dropped
        a.close()


if __name__ == "__main__":
    unittest.main()
