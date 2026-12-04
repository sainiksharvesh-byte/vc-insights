import unittest

from pipeline.extract.drhp_facts import check_label, numbers_on_page
from pipeline.extract.industry import name_in_text, subject_type_for, verify_claim
from pipeline.extract.pdftext import classify_industry_page, find_section, select_industry_pages
from pipeline.periods import parse_filing_period

CONSUMER_PAGE = """2.2 Evolving consumer preferences
Consumers are increasingly seeking experiential dining over routine meals, and younger
diners eat out 3.4 times a month on average. Tier 2 consumers are trading up to premium
formats as disposable incomes rise."""


def claim(**kw):
    base = {"kind": "consumer_behaviour", "subject": "Indian urban diners",
            "statement": "Younger diners eat out 3.4 times a month.",
            "quote": "younger diners eat out 3.4 times a month on average"}
    return {**base, **kw}


class Claims(unittest.TestCase):
    def setUp(self):
        self.nums = numbers_on_page(CONSUMER_PAGE)

    def test_exact_quote_kept(self):
        self.assertEqual(verify_claim(claim(), CONSUMER_PAGE, self.nums), (True, "quote verified"))

    def test_quote_across_line_break_kept(self):
        keep, _ = verify_claim(claim(quote="Tier 2 consumers are trading up to premium formats"),
                               CONSUMER_PAGE, self.nums)
        self.assertTrue(keep)

    def test_invented_quote_rejected(self):
        keep, reason = verify_claim(claim(quote="Consumers prefer cooking at home to save money"),
                                    CONSUMER_PAGE, self.nums)
        self.assertFalse(keep)
        self.assertEqual(reason, "quote not on page")

    def test_statement_with_new_number_rejected(self):
        keep, reason = verify_claim(claim(statement="Younger diners eat out 5 times a month."),
                                    CONSUMER_PAGE, self.nums)
        self.assertFalse(keep)
        self.assertIn("number", reason)


class Names(unittest.TestCase):
    def test_name_found_ignoring_ltd(self):
        self.assertTrue(name_in_text("Westlife Foodworld Ltd.", "Westlife Foodworld Limited 2,391.2"))
        self.assertFalse(name_in_text("Jubilant FoodWorks Ltd.", "Westlife Foodworld Limited"))
        # a common phrase inside the name is not enough
        self.assertFalse(name_in_text("Made Up Foods Pvt Ltd", "costs are made up of food and rent"))
        self.assertTrue(name_in_text("Barbeque-Nation Hospitality", "Barbeque-Nation Hospitality Limited"))

    def test_subject_types(self):
        co = "Hunger Pangs Limited"
        self.assertEqual(subject_type_for("Hunger Pangs", co), "company")
        self.assertEqual(subject_type_for("the company", co), "company")
        self.assertEqual(subject_type_for("India full-service dining market", co), "market")
        self.assertEqual(subject_type_for("Sapphire Foods India Ltd.", co), "peer")


class MarketLabels(unittest.TestCase):
    def test_usd_market_size_allowed(self):
        f = {"metric": "market_size", "metric_label": "Indian food services market size",
             "unit": "USD billion", "quote": "market size of USD 22.09 billion"}
        self.assertEqual(check_label(f)[0]["metric"], "market_size")

    def test_cagr_in_inr_relabelled(self):
        f = {"metric": "market_cagr", "metric_label": "CAGR", "unit": "INR billion", "quote": "CAGR"}
        self.assertEqual(check_label(f)[0]["metric"], "other")


class IndustryPeriods(unittest.TestCase):
    def test_ranges_and_projections(self):
        self.assertEqual(parse_filing_period("FY2025-FY2030F"), ("FY2025-FY2030", "range"))
        self.assertEqual(parse_filing_period("FY25-30"), ("FY2025-FY2030", "range"))
        self.assertEqual(parse_filing_period("CY2020-CY2025"), ("CY2020-CY2025", "range"))
        self.assertEqual(parse_filing_period("FY2030P"), ("FY2029-30", "fiscal_year_projected"))
        self.assertEqual(parse_filing_period("CY2025"), ("CY2025", "calendar_year"))

    def test_quarters(self):
        self.assertEqual(parse_filing_period("Q1-FY2026"), ("FY2026-Q1", "quarter"))
        self.assertEqual(parse_filing_period("Q2 FY2027"), ("FY2027-Q2", "quarter"))
        self.assertEqual(parse_filing_period("CY2025-Q2"), ("CY2025-Q2", "quarter"))

    def test_old_forms_unchanged(self):
        self.assertEqual(parse_filing_period("FY 2016-17"), ("FY2016-17", "fiscal_year"))
        self.assertEqual(parse_filing_period("Fiscal 2026"), ("FY2025-26", "fiscal_year"))


class Sections(unittest.TestCase):
    PAGES = (["TABLE OF CONTENTS\nINDUSTRY OVERVIEW ........ 128\nOUR BUSINESS ...... 172"] + ["x"] * 11 +
             ["128\nINDUSTRY OVERVIEW\nIndia GDP grew; inflation eased; repo rate; IMF; GDP.",
              "The India food services market size is INR 5,000 billion, a CAGR of 11.2% "
              "over FY2025-FY2030F; organised segment share of 45.1%. " * 2,
              CONSUMER_PAGE * 3,
              "5.1 Financial Benchmarking\nCompany FY24 FY25\nWestlife Foodworld Ltd. 2,391.2 2,450.1\n"
              "Speciality Restaurants Ltd. 401.3 450.2\nSapphire Foods India Ltd. 2,594.4 2,880.0\n"
              "Restaurant Brands Asia Ltd. 2,437.5 2,551.0\nBarbeque-Nation Hospitality Ltd. 1,254.3 1,231.8\n"
              "Devyani International Ltd. 4,951.0 5,556.0",
              "172\nOUR BUSINESS\nWe operate restaurants."])

    def test_section_found_not_toc(self):
        self.assertEqual(find_section(self.PAGES, "INDUSTRY OVERVIEW", ["OUR BUSINESS"]), (13, 16))

    def test_pages_sorted_by_kind(self):
        self.assertEqual(classify_industry_page(self.PAGES[12])[0], "macro")
        chosen = select_industry_pages(self.PAGES, 13, 16, {"market": 2, "consumer": 2, "peer": 2})
        self.assertEqual(chosen, {"market": [14], "consumer": [15], "peer": [16]})


if __name__ == "__main__":
    unittest.main()
