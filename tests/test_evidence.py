import unittest

from pipeline.evidence import gaps, profile, sample_size, summarise
from pipeline.products import products_in
from pipeline.site.companies import NOT_COMPANY_KIND, possessive
from pipeline.site.workbench import inv_key


class Evidence(unittest.TestCase):
    def test_profile(self):
        e = profile({"title": "Buying sunscreen", "abstract": "A survey of 312 consumers aged 18-25 in Pune used PLS-SEM."})
        self.assertEqual(e["n"], 312)
        self.assertIn("survey", e["methods"])
        self.assertIn("sem", e["methods"])
        self.assertEqual(e["states"], ["Maharashtra"])
        self.assertNotIn("elderly", e["groups"])          # "aged 18-25" is not older adults

    def test_sample_ignores_years(self):
        self.assertIsNone(sample_size("Data from 2019 and 2021 were compared."))
        self.assertEqual(sample_size("n = 1,250 households"), 1250)

    def test_acronyms_need_capitals(self):
        self.assertNotIn("sem", profile({"title": "", "abstract": "We sem-inar"})["methods"])

    def test_gaps(self):
        ev = summarise([{"title": "t", "abstract": "A survey of 150 students in Chennai.", "year": 2019}])
        g = " ".join(gaps(ev))
        self.assertIn("Only 1 study", g)
        self.assertIn("No experiment", g)
        self.assertIn("North", g)


class Matching(unittest.TestCase):
    def test_run_together_spelling(self):
        self.assertIn("kirana", products_in("incumbent momand-pop stores lost share"))

    def test_plural(self):
        self.assertIn("shampoo", products_in("New shampoos launched"))


class Registry(unittest.TestCase):
    def test_possessive(self):
        self.assertEqual(possessive("kwality wall s"), "kwality walls")

    def test_not_company(self):
        self.assertTrue(NOT_COMPANY_KIND.search("Indian supernatural multilingual television series"))
        self.assertFalse(NOT_COMPANY_KIND.search("Indian dairy cooperative"))

    def test_investor_key(self):
        self.assertEqual(inv_key("Sauce VC"), inv_key("Sauce"))
        self.assertEqual(inv_key("Bertelsmann India Investments"), "bertelsmann")
        self.assertEqual(inv_key("Peak XV Partners"), "peak xv")


class Directory(unittest.TestCase):
    def test_split_keeps_brackets_whole(self):
        from pipeline.directory import split_names
        self.assertEqual(split_names("Diageo (McDowell's, Black Dog), Pernod Ricard, Mohan Meakin (Old Monk)"),
                         ["Diageo (McDowell's, Black Dog)", "Pernod Ricard", "Mohan Meakin (Old Monk)"])
        self.assertEqual(split_names("Marks & Spencer, H&M, etc"), ["Marks & Spencer", "H&M"])
        self.assertEqual(split_names("Amazon Basics Car Care (Softspun"), ["Amazon Basics Car Care"])

    def test_variants_owner_before_bracket_brand(self):
        from pipeline.directory import variants
        v = variants("Adani Wilmar (Fortune)")
        self.assertLess(v.index("Adani Wilmar"), v.index("Fortune"))
        self.assertNotIn("Fortune India", v)
        self.assertIn("AU Small Finance Bank", variants("AU SFB"))
        self.assertIn("Britannia Industries", variants("Britannia"))


if __name__ == "__main__":
    unittest.main()
