import unittest

from pipeline.extract.drhp_facts import (check_label, metric_key, normalise_unit, numbers_on_page,
                                         verify_fact)
from pipeline.extract.pdftext import score_page, select_pages
from pipeline.periods import parse_filing_period

PAGE = """Key Performance Indicator   Units   Fiscal 2026   Fiscal 2025
Revenue from operations     ₹ million   1,569.43   1,065.64
EBITDA Margin               %          18.25      (2.10)
Number of restaurants       Number     34         28
Our total income increased by 47.29% from ₹1,065.64 million in fiscal 2025."""


def fact(**kw):
    base = {"subject": "X Limited", "metric": "revenue_from_operations", "metric_label": "Revenue",
            "value_as_written": "1,569.43", "value": 1569.43, "unit": "INR million",
            "period": "Fiscal 2026", "quote": "Revenue from operations 1,569.43"}
    return {**base, **kw}


class Verify(unittest.TestCase):
    def setUp(self):
        self.nums = numbers_on_page(PAGE)

    def test_real_number_kept(self):
        self.assertEqual(verify_fact(fact(), PAGE, self.nums), (True, "verified"))

    def test_invented_number_rejected(self):
        keep, reason = verify_fact(fact(value_as_written="1,600.00", value=1600.0), PAGE, self.nums)
        self.assertFalse(keep)
        self.assertEqual(reason, "number not found on page")

    def test_mismatched_value_rejected(self):
        keep, _ = verify_fact(fact(value=15694.3), PAGE, self.nums)
        self.assertFalse(keep)

    def test_bracket_negative(self):
        keep, _ = verify_fact(fact(metric="ebitda_margin", value_as_written="(2.10)", value=-2.1,
                                   unit="percent", quote="EBITDA Margin (2.10)"), PAGE, self.nums)
        self.assertTrue(keep)

    def test_number_with_words_around_it(self):
        # industry reports: "₹1,569.43 million", "~47.29%"; a range is not one value
        for written in ("₹1,569.43 million", "~1,569.43", "INR 1,569.43 Mn"):
            self.assertTrue(verify_fact(fact(value_as_written=written), PAGE, self.nums)[0], written)
        keep, reason = verify_fact(fact(value_as_written="18.25-47.29%", value=18.25), PAGE, self.nums)
        self.assertEqual((keep, reason), (False, "value_as_written is not a number"))

    def test_percent_in_sentence(self):
        keep, _ = verify_fact(fact(metric="revenue_growth", value_as_written="47.29%", value=47.29,
                                   unit="percent", quote="total income increased by 47.29%"),
                              PAGE, self.nums)
        self.assertTrue(keep)


class Units(unittest.TestCase):
    def test_money_to_crore(self):
        self.assertEqual(normalise_unit(1569.43, "INR million"), (156.943, "INR crore"))
        self.assertEqual(normalise_unit(18.25, "percent"), (18.25, "percent"))

    def test_other_metric_key(self):
        self.assertEqual(metric_key(fact(metric="other", metric_label="Average spend per cover")),
                         "other:average_spend_per_cover")


class LabelCheck(unittest.TestCase):
    """The two real mistakes seen on the Hunger Pangs DRHP, page 114."""

    def test_ronw_filed_as_nim_is_relabelled(self):
        f, note = check_label(fact(metric="net_interest_margin", metric_label="Return on Net Worth",
                                   unit="percent", quote="RoNW (24.00)"))
        self.assertEqual(f["metric"], "other")
        self.assertEqual(metric_key(f), "other:return_on_net_worth")
        self.assertIn("relabelled", note)

    def test_pe_filed_as_aov_is_relabelled(self):
        f, note = check_label(fact(metric="average_order_value", metric_label="P/E ratio",
                                   unit="times", quote="Industry P/E 130.29"))
        self.assertEqual(f["metric"], "other")
        self.assertIsNotNone(note)

    def test_correct_label_passes(self):
        f, note = check_label(fact(metric="return_on_net_worth", metric_label="Return on Net Worth",
                                   unit="percent", quote="RoNW (24.00)"))
        self.assertEqual(f["metric"], "return_on_net_worth")
        self.assertIsNone(note)

    def test_wrong_unit_relabelled(self):
        f, _ = check_label(fact(metric="ebitda_margin", metric_label="EBITDA margin", unit="INR crore"))
        self.assertEqual(f["metric"], "other")

    def test_per_share_stays_in_rupees(self):
        self.assertEqual(normalise_unit(5.2, "INR", "eps"), (5.2, "INR"))
        self.assertEqual(normalise_unit(1569.43, "INR million", "revenue_from_operations"),
                         (156.943, "INR crore"))


class FilingPeriods(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(parse_filing_period("Fiscal 2026"), ("FY2025-26", "fiscal_year"))
        self.assertEqual(parse_filing_period("FY26"), ("FY2025-26", "fiscal_year"))
        self.assertEqual(parse_filing_period("Financial Year 2024-25"), ("FY2024-25", "fiscal_year"))
        self.assertEqual(parse_filing_period("three months ended June 30, 2026"),
                         ("3M to 2026-06", "partial"))
        self.assertEqual(parse_filing_period("as of March 31, 2026"), ("2026-03-31", "point"))


class PageSelection(unittest.TestCase):
    def test_kpi_page_beats_boilerplate(self):
        pages = ["Definitions and abbreviations. Glossary of terms.", PAGE, "Outstanding litigation"]
        self.assertGreater(score_page(PAGE), score_page(pages[0]))
        self.assertEqual(select_pages(pages, 1), [2])


if __name__ == "__main__":
    unittest.main()
