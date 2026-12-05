import unittest

from pipeline.collectors.companies_wd import is_business, norm
from pipeline.deals import money, parse
from pipeline.finparse import parse as fin
from pipeline.site.companies import not_company


class Deals(unittest.TestCase):
    def test_usd_seed(self):
        d = parse("Sneaker brand Zaydn raises $681K in seed round led by IPV")
        self.assertEqual(d["round"], "Seed")
        self.assertAlmostEqual(d["usd_m"], 0.681)
        self.assertEqual(d["investors"], ["IPV"])

    def test_inr_crore(self):
        d = parse("Snitch raises Rs 110 crore in Series B funding led by 360 ONE Asset")
        self.assertEqual(d["currency"], "INR")
        self.assertEqual(d["inr_cr"], 110)
        self.assertEqual(d["round"], "Series B")

    def test_valuation_kept_apart(self):
        d = parse("Zepto raises $450 million at a $7 billion valuation")
        self.assertEqual(d["usd_m"], 450)
        self.assertEqual(d["valuation_usd_m"], 7000)

    def test_money(self):
        self.assertEqual(money(1200), "$1.2B")
        self.assertEqual(money(27), "$27M")
        self.assertEqual(money(0.68), "$680K")


class Names(unittest.TestCase):
    def test_norm(self):
        self.assertEqual(norm("Nestle India Ltd."), "nestle")
        self.assertEqual(norm("Marico Limited"), "marico")
        self.assertEqual(norm("India Gate"), "india gate")

    def test_people_are_not_businesses(self):
        person = {"claims": {"P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q5"}}}}],
                             "P112": [{"mainsnak": {"datavalue": {"value": {"id": "Q1"}}}}]}}
        self.assertFalse(is_business(person))

    def test_branches_and_ngos_are_not_companies(self):
        self.assertTrue(not_company({"description": "branch of Bank of Maharashtra", "type": []}))
        self.assertTrue(not_company({"description": "Indian NGO", "type": ["Q163740"]}))
        self.assertFalse(not_company({"description": "Indian private sector bank", "type": ["Q22687"]}))



class Financials(unittest.TestCase):
    def test_revenue_and_loss(self):
        p = fin("Zepto doubles revenue in FY26, losses widen to Rs 5,905 Cr")
        self.assertEqual((p["company"], p["fy"]), ("Zepto", "FY26"))
        f = {x["metric"]: x for x in p["figures"]}
        self.assertEqual(f["revenue"]["growth"], 100)
        self.assertEqual(f["loss"]["inr_cr"], 5905)
        self.assertEqual(f["loss"]["direction"], "widened")

    def test_two_figures_one_clause_each(self):
        p = fin("Dhan parent posts Rs 905 Cr revenue and Rs 326 Cr profits in FY26")
        f = {x["metric"]: x["inr_cr"] for x in p["figures"]}
        self.assertEqual(f, {"revenue": 905, "profit": 326})
        self.assertTrue(p["parent"])

    def test_names(self):
        self.assertEqual(fin("Zetwerk’s revenue rebounds 24% to Rs 15,900 Cr in FY26")["company"], "Zetwerk")
        self.assertEqual(fin("boAt’s FY25 revenue falls 5% to Rs 3,097 Cr; loss narrows")["company"], "boAt")
        self.assertEqual(fin("Ice cream brand Hocco's revenue jumps 60% to Rs 225 crore in FY25")["company"], "Hocco")
        self.assertEqual(fin("Razorpay consolidated revenue grows 17% in FY26 to Rs 4,401 crore")["company"], "Razorpay")
        self.assertEqual(fin("Mamaearth parent Honasa Consumer Q2 net profit rises 30% to Rs 39 crore")["company"], "Honasa Consumer")
        self.assertEqual(fin("TBX (formerly TransBnk) revenue jumps over 5X to Rs 80 Cr in FY26")["company"], "TBX")

    def test_quarters_and_plans(self):
        self.assertEqual(fin("Swiggy reports net loss of Rs 1,092 crore in Q2")["quarter"], "Q2")
        self.assertIsNone(fin("Iceberg Organic targets Rs 750 crore revenue with 100+ outlets by 2029"))
        self.assertIsNone(fin("Air India gets a Rs 30,000-crore lifeline, but can its new CEO cut the losses?"))

    def test_lakh_crore(self):
        self.assertEqual(parse("Reliance revenue at Rs 10 lakh crore")["inr_cr"], 1e6)



class SharkTank(unittest.TestCase):
    def test_terms(self):
        from pipeline.collectors.sharktank import money_terms
        self.assertEqual(money_terms("₹50 lakhs for 5% equity"), (0.5, 5.0, 10.0))
        self.assertEqual(money_terms("₹ 1 Crore for 1.5% equity"), (1.0, 1.5, 66.67))
        self.assertEqual(money_terms("No deal"), (None, None, None))

    def test_grid_spans(self):
        from pipeline.collectors.sharktank import grid
        g = grid('<tr><th rowspan="2">Ep</th><th>Brand</th></tr><tr><td>A</td></tr>')
        self.assertEqual([[t for _, t in r] for r in g], [["Ep", "Brand"], ["Ep", "A"]])



class Placement(unittest.TestCase):
    def test_listed_names(self):
        from pipeline.site.companies import name_industry
        self.assertEqual(name_industry("Bikaji Foods International"), "food_beverage")
        self.assertEqual(name_industry("HDFC Bank"), "banking")
        self.assertEqual(name_industry("Tata Steel"), "")

    def test_wikipedia_categories(self):
        from pipeline.collectors.wiki_companies import SKIP, industry_of
        self.assertEqual(industry_of(["Food and drink companies of India", "Breweries in India"]), "alcoholic_beverages")
        self.assertEqual(industry_of(["Cosmetics companies of India"]), "beauty_personal_care")
        self.assertEqual(industry_of(["Mining companies of India"]), "")
        self.assertTrue(SKIP.search("Defence companies of India"))


if __name__ == "__main__":
    unittest.main()
