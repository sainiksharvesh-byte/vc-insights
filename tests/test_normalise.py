import unittest

from pipeline.extract.normalise import clean_slug, finalise_fact


def f(**kw):
    base = {"subject": "X", "metric": "other", "metric_label": "x", "value_as_written": "1",
            "value": 1.0, "unit": "INR million", "period": "FY2025", "quote": ""}
    return {**base, **kw}


class RealMistakes(unittest.TestCase):
    """Each case is a fact seen in the first real run."""

    def test_per_case_stays_in_rupees(self):          # Coca-Cola showed 0.00 INR crore
        out = finalise_fact(f(metric_label="Realization per case", value=312.5, unit="INR"))
        self.assertEqual((out["value"], out["unit"]), (312.5, "INR"))

    def test_merchants_in_millions_is_a_count(self):   # Razorpay showed 43.05 INR crore
        out = finalise_fact(f(metric_label="Annual transacting merchants", value=430.5))
        self.assertEqual((out["value"], out["unit"]), (430.5, "million (count)"))

    def test_tpv_stays_money(self):
        out = finalise_fact(f(metric_label="Platform TPV", value=16167460))
        self.assertEqual(out["unit"], "INR crore")
        self.assertEqual(out["metric"], "tpv")

    def test_volume_over_100_percent_flagged(self):    # Coca-Cola volume 818.20 %
        out = finalise_fact(f(metric_label="Volume", value=818.2, unit="percent"))
        self.assertEqual(out["unit"], "unclear")

    def test_growth_over_100_percent_ok(self):         # quick commerce CAGR 102.39 %
        out = finalise_fact(f(metric="market_cagr", metric_label="CAGR FY2020-FY2026", value=102.39,
                              unit="percent", quote="CAGR 102.39%"))
        self.assertEqual(out["unit"], "percent")

    def test_footnotes_and_units_dropped_from_label(self):   # "EBITDA margin 5", "EBITDA (Rs million)"
        self.assertEqual(clean_slug("EBITDA margin 5"), "ebitda_margin")
        self.assertEqual(clean_slug("EBITDA (Rs. million)"), "ebitda")
        out = finalise_fact(f(metric_label="EBITDA margin 5", value=22.06, unit="percent"))
        self.assertEqual(out["metric"], "ebitda_margin")
        out = finalise_fact(f(metric_label="Profit after tax (PAT) (Rs million)", value=5345.1))
        self.assertEqual((out["metric"], out["value"], out["unit"]), ("pat", 534.51, "INR crore"))

    def test_margin_in_money_not_renamed(self):
        out = finalise_fact(f(metric_label="EBITDA margin", value=5018.9, unit="INR million"))
        self.assertTrue(out["metric"].startswith("other:"))

    def test_unparsed_period_noted(self):
        out = finalise_fact(f(metric_label="Revenue", period="as of end of reporting period"))
        self.assertIn("period not understood", out["notes"])


if __name__ == "__main__":
    unittest.main()
