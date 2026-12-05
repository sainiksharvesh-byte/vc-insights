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
        self.assertIn("kirana", products_in("Survey of momand-pop stores in Pune"))     # glued hyphen term
        self.assertIn("ecommerce", products_in("Indian ecommerce buyers"))
        self.assertNotIn("shampoo", products_in("Champions of the poor"))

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

    def test_people_and_regulators_dropped(self):
        title = "Bhuvan Bam backs Bingo; NPCI clears new UPI feature"
        got = verify([{"name": "Bhuvan Bam", "kind": "person", "role": "subject", "parent": "", "new": False},
                      {"name": "Bingo", "kind": "brand", "role": "other", "parent": "", "new": False},
                      {"name": "NPCI", "kind": "company", "role": "subject", "parent": "", "new": True}], title)
        self.assertEqual([n["name"] for n in got], ["Bingo"])


class NewsClean(unittest.TestCase):
    def art(self, i, title, source, day="2026-11-10"):
        return {"id": i, "title": title, "source": source, "published": day + "T08:00:00", "topics": ["shampoo"]}

    def test_same_story_grouped(self):
        from pipeline.newsclean import stories
        arts = [self.art("a", "Marico launches Parachute protein shampoo in India", "Mint"),
                self.art("b", "Marico launches new Parachute protein shampoo", "Economic Times", "2026-11-11"),
                self.art("c", "Dabur Q2 profit rises 8%", "Mint"),
                self.art("d", "Marico launches Parachute protein shampoo", "Mint", "2026-11-12")]   # same outlet: kept apart
        g = stories(arts)
        self.assertEqual(g["a"], ["a", "b"])
        self.assertIn("c", g)
        self.assertIn("d", g)

    def test_india_and_reports(self):
        from pipeline.newsclean import is_india, is_report
        self.assertTrue(is_india({"title": "Truth & Hair raises Rs 5.4 crore", "source": "Dealroom"}))
        self.assertTrue(is_india({"title": "Shampoo brand raises seed round", "source": "Inc42"}))
        self.assertFalse(is_india({"title": "Ulta Beauty raises annual forecast", "source": "Reuters"}))
        self.assertTrue(is_report({"title": "Shampoo Market Size, Share & Trends [2034]", "source": "Fortune Business Insights"}))
        self.assertFalse(is_report({"title": "Marico launches shampoo", "source": "Mint", "event": "launch"}))

    def test_wrong_product(self):
        from pipeline.newsclean import wrong_topic
        self.assertTrue(wrong_topic("Drools launches dog shampoo range", {"industry": "beauty"}))
        self.assertFalse(wrong_topic("Drools launches dog shampoo range", {"industry": "pet_care"}))
        self.assertTrue(wrong_topic("Best car perfume for summer", {"industry": "beauty"}))
        self.assertFalse(wrong_topic("Marico launches protein shampoo", {"industry": "beauty"}))


class Summaries(unittest.TestCase):
    FACTS = [{"n": 1, "text": "Companies named most often in business headlines in the last 12 months: Marico (8), Head & Shoulders (1)."},
             {"n": 2, "text": "Funding headline, Nov 2026: \"Puresta raises $3.5M, launches AI skincare platform EVERQ in India\" (Dealroom)."},
             {"n": 3, "text": "Readers of the English Wikipedia article 'Shampoo': 70,123 in the last 12 months, -4% vs the 12 months "
                              "before; the median product changed -9%, so Shampoo did 5 points better than a typical product."}]

    def check(self, text, facts):
        from pipeline.extract.summaries import verify
        return verify([{"text": text, "facts": facts}], self.FACTS, "Shampoo shampoo Beauty and personal care")

    def test_good_sentence_kept(self):
        self.assertTrue(self.check("Marico is the most active company, named in 8 business headlines.", [1]))
        self.assertTrue(self.check("Reader interest held up 5 points better than a typical product.", [3]))

    def test_invented_number_dropped(self):
        self.assertFalse(self.check("Marico is named in 9 business headlines.", [1]))
        self.assertFalse(self.check("Marico is named in 81 headlines.", [1]))        # "8" must not cover "81"

    def test_invented_name_dropped(self):
        self.assertFalse(self.check("Marico and Dabur lead the category.", [1]))

    def test_name_must_be_in_cited_fact(self):
        self.assertFalse(self.check("Puresta raised $3.5M.", [1]))          # true, but cites the wrong fact
        self.assertTrue(self.check("Puresta raised $3.5M in November.", [2]))

    def test_hype_and_uncited_dropped(self):
        self.assertFalse(self.check("Shampoo demand is booming.", [3]))
        self.assertFalse(self.check("Marico leads.", []))


class Momentum(unittest.TestCase):
    def test_interest_change(self):
        from pipeline.momentum import _months_back, interest_change
        m = _months_back(24)
        months = {x: 200 for x in m[:12]} | {x: 100 for x in m[12:]}
        self.assertAlmostEqual(interest_change(months), 100.0)
        self.assertIsNone(interest_change({x: 10 for x in m}))          # too few readers

    def test_research_change(self):
        from pipeline.momentum import NOW, research_change
        y = NOW.year - 1
        years = {str(k): 10 for k in (y, y - 1, y - 2)} | {str(k): 5 for k in (y - 3, y - 4, y - 5)}
        self.assertAlmostEqual(research_change(years), 100.0)


class PageParts(unittest.TestCase):
    def test_signals_render_with_interest_data(self):      # the site build once failed on this path
        from pipeline.site import build
        from pipeline.site.research import signals_html
        s = {"interest_rel": 5.0, "interest": -4.0, "interest_median": -9.0, "interest_checked": True,
             "interest_series": [("2026-0%d" % m, 100 * m) for m in range(1, 10)], "research": 33.0,
             "deals": 2, "entrants": 1, "news_90": 5, "news_prev_90": 3, "news_ok": True}
        out = signals_html(s, build)
        self.assertIn('class="spark"', out)
        self.assertIn("+5 pts", out)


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
