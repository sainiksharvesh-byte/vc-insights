import unittest

from pipeline.collectors.companies_wd import is_business, norm
from pipeline.deals import money, parse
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


if __name__ == "__main__":
    unittest.main()
