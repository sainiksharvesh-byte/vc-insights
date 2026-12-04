import tempfile
import unittest
from pathlib import Path

from pipeline import filestore
from pipeline.collectors.news import article_id, clean_title, event_type
from pipeline.collectors.papers import key_findings, rebuild_abstract, relevant
from pipeline.config import load_industries, load_products, load_theories
from pipeline.drivers import drivers_in
from pipeline.extract.news_names import verify
from pipeline.products import mentions, products_in, search_query, theories_in


class Taxonomy(unittest.TestCase):
    def test_structure(self):
        inds, T = load_industries(), load_products()
        for tid, t in T.items():
            self.assertIn(t["industry"], inds, tid)
            self.assertTrue(t["terms"], tid)
            self.assertIn(t["category"], T, tid)
            for a in t["alt"]:
                self.assertIn(a, T, f"{tid} alternative {a}")
        self.assertGreater(sum(1 for t in T.values() if t["kind"] == "product"), 200)

    def test_theories_have_text(self):
        for tid, t in load_theories().items():
            self.assertTrue(t["idea"] and t["so_what"] and t["patterns"], tid)

    def test_matching(self):
        self.assertTrue(mentions("Adoption of UPI among students", "upi"))
        self.assertFalse(mentions("they sip tea", "mutual_funds"))          # SIP must be capitals
        self.assertTrue(mentions("monthly SIP inflows", "mutual_funds"))
        self.assertTrue(mentions("Marico forays into shampoos", "shampoo"))
        self.assertIn("beer", products_in("Indian beer industry", "alcoholic_beverages"))
        self.assertIn("utaut", theories_in("we extend UTAUT2 with trust"))

    def test_query_has_no_commas(self):        # commas separate OpenAlex filters
        for tid, t in load_products().items():
            self.assertNotIn(",", search_query(t, "d2c"), tid)


class Papers(unittest.TestCase):
    def test_rebuild_abstract(self):
        self.assertEqual(rebuild_abstract({"Trust": [0], "drives": [1], "adoption.": [2]}), "Trust drives adoption.")

    def test_findings_are_unchanged_sentences(self):
        a = ("This study examines UPI use among Indian students. A survey of 400 users was run. "
             "The results show that trust and habit significantly predict continued use. "
             "Implications for banks are discussed.")
        self.assertEqual(key_findings(a), ["The results show that trust and habit significantly predict continued use."])

    def test_structured_abstract_uses_findings_part(self):
        a = ("Purpose This paper studies skincare buyers in India. Design/methodology/approach A survey. "
             "Findings Price matters less than ingredients. Young buyers trust reviews. "
             "Originality/value First study of its kind.")
        self.assertEqual(key_findings(a), ["Price matters less than ingredients.", "Young buyers trust reviews."])

    def test_relevance(self):
        good = ("The Indian beer dichotomy: risk and benefit perception and consumer behavior",
                "We survey beer consumers in India. Consumers weigh risks. Purchase intention follows attitude.")
        chem = ("Characterization of non-alcoholic beers in Finland and China",
                "Lager, India pale ale and pilsner beers were tested with panels of consumers and users.")
        self.assertTrue(relevant(*good, "beer"))
        self.assertFalse(relevant(*chem, "beer"))      # India only as a beer style

    def test_drivers_from_findings(self):
        d = drivers_in({"findings": ["Price and natural ingredients significantly influence purchase intention."]})
        self.assertIn("price", d)
        self.assertIn("ingredients", d)


class News(unittest.TestCase):
    def test_event_types(self):
        cases = {"Truth & Hair raises Rs 5.4 crore in seed funding": "funding",
                 "Minimalist raised $15 million from Peak XV": "funding",
                 "The Right Shampoo Can Transform Your Hair. These Are the Ones Worth Buying.": "buyer_guide",
                 "Ulta Beauty raises annual forecast on strong demand for cosmetics products": "financials",
                 "L'Oréal to acquire majority stake in Innovist": "acquisition",
                 "Marico forays into shampoos under Parachute Advansed brand": "launch",
                 "Marico launches integrated campaign for Parachute Advansed Protein Shampoo": "marketing",
                 "Your Toothpaste, Shampoos & Soaps Will Now Have Veg & Non-Veg Labels On Them": "regulation",
                 "Best Anti-Dandruff Shampoos for Oily Scalp in India for 2026": "buyer_guide"}
        for title, kind in cases.items():
            self.assertEqual(event_type(title), kind, title)

    def test_titles_and_ids(self):
        self.assertEqual(clean_title("Nykaa brings Oribe to India - BMI", "BMI"), "Nykaa brings Oribe to India")
        self.assertEqual(article_id("A b", "X"), article_id("a  B", "x"))

    def test_names_must_be_in_headline(self):
        title = "Ranveer Singh, boAt's Aman Gupta launch men's grooming brand H.I.M"
        got = verify([{"name": "H.I.M", "role": "subject", "parent": "", "new": True},
                      {"name": "Mamaearth", "role": "other", "parent": "", "new": False},     # not in headline
                      {"name": "India", "role": "other", "parent": "", "new": False}], title)  # generic
        self.assertEqual([n["name"] for n in got], ["H.I.M"])


class FileMerge(unittest.TestCase):
    def test_union_by_id_and_topics(self):
        d = Path(tempfile.mkdtemp())
        ours, theirs = d / "ours" / "articles" / "2026-12.jsonl", d / "theirs" / "articles" / "2026-12.jsonl"
        filestore.write_jsonl(ours, {"a": {"id": "a", "published": "2026-12-01", "topics": ["shampoo"]},
                                     "b": {"id": "b", "published": "2026-12-02", "topics": ["upi"]}})
        filestore.write_jsonl(theirs, {"a": {"id": "a", "published": "2026-12-01", "topics": ["haircare"]},
                                       "c": {"id": "c", "published": "2026-12-03", "topics": ["beer"]}})
        filestore.merge_tree(d / "ours", d / "theirs")
        got = filestore.read_jsonl(theirs)
        self.assertEqual(sorted(got), ["a", "b", "c"])
        self.assertEqual(got["a"]["topics"], ["haircare", "shampoo"])

    def test_newer_topic_search_wins(self):
        d = Path(tempfile.mkdtemp())
        filestore.write_json(d / "o" / "topics" / "beer.json", {"id": "beer", "fetched_at": "2026-12-05", "papers": ["W2"]})
        filestore.write_json(d / "t" / "topics" / "beer.json", {"id": "beer", "fetched_at": "2026-12-01", "papers": ["W1"]})
        filestore.merge_tree(d / "o", d / "t")
        self.assertEqual(filestore.read_json(d / "t" / "topics" / "beer.json")["papers"], ["W2"])


if __name__ == "__main__":
    unittest.main()
