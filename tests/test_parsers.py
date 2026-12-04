"""Run with:  python -m unittest discover tests"""
import unittest

from pipeline.collectors.sebi_drhp import (classify_doc_type, extract_company, find_pdf_on_detail,
                                           parse_listing)
from pipeline.collectors.upi import parse_npci_table
from pipeline.periods import parse_indian_date, parse_period


class Periods(unittest.TestCase):
    def test_fiscal_years(self):
        self.assertEqual(parse_period("2016-17"), ("FY2016-17", "fiscal_year"))
        self.assertEqual(parse_period("FY 2023-2024"), ("FY2023-24", "fiscal_year"))

    def test_months(self):
        self.assertEqual(parse_period("April 2023"), ("2023-04", "month"))
        self.assertEqual(parse_period("Nov-26"), ("2026-11", "month"))
        self.assertEqual(parse_period("Mar'25"), ("2025-03", "month"))
        self.assertEqual(parse_period("2023-04"), ("2023-04", "month"))

    def test_garbage(self):
        self.assertIsNone(parse_period("Total"))
        self.assertIsNone(parse_period(""))

    def test_sebi_date(self):
        self.assertEqual(parse_indian_date("Dec 03, 2026"), "2026-12-03")


class NpciTable(unittest.TestCase):
    def test_typical_npci_layout(self):
        rows = [
            ["UPI Product Statistics"],
            [],
            ["Month", "No. of Banks live on UPI", "Volume (in Mn)", "Value (in Cr.)"],
            ["Nov-26", "690", "21,450.12", "28,10,000.55"],
            ["Oct-26", "688", "20,900.00", "27,50,000.00"],
            ["Total", "", "", ""],
        ]
        recs, warnings = parse_npci_table(rows)
        self.assertEqual(warnings, [])
        self.assertEqual([r["period"] for r in recs], ["2026-11", "2026-10"])
        self.assertAlmostEqual(recs[0]["volume"], 21450.12)
        self.assertAlmostEqual(recs[0]["value"], 2810000.55)

    def test_units_are_converted(self):
        rows = [["Month", "Volume (in Crore)", "Value (in Lakh)"], ["Apr 2025", "100", "500"]]
        recs, _ = parse_npci_table(rows)
        self.assertAlmostEqual(recs[0]["volume"], 1000.0)   # 100 crore = 1000 million
        self.assertAlmostEqual(recs[0]["value"], 5.0)       # 500 lakh = 5 crore

    def test_no_header(self):
        recs, warnings = parse_npci_table([["a", "b"], ["1", "2"]])
        self.assertEqual(recs, [])
        self.assertTrue(warnings)


SEBI_LISTING = """
<table id='sample_1'><thead><tr><th>Date</th><th>Title</th></tr></thead><tbody>
<tr role='row' class='odd'><td>Dec 03, 2026</td>
<td><a href="https://www.sebi.gov.in/filings/public-issues/dec-2026/razorpay-software-limited-udrhp-i_83084.html" target="_blank"
 title="Razorpay Software Limited – UDRHP-I <br><a href= 'https://www.sebi.gov.in/sebi_data/commondocs/dec-2026/Razorpay%20Software%20Limited-p_p.pdf' style=color:#000000> Razorpay Software Limited – Draft Abridged Prospectus</a>"
 class="points"> Razorpay Software Limited – UDRHP-I <br><a href= 'https://www.sebi.gov.in/sebi_data/commondocs/dec-2026/Razorpay%20Software%20Limited-p_p.pdf'> Abridged</a></a></td></tr>
<tr role='row' class='odd'><td>Nov 19, 2026</td>
<td><a href="https://www.sebi.gov.in/filings/public-issues/nov-2026/chartered-speed-limited-addendum-to-the-drhp_105815.html"
 title="Chartered Speed Limited_Addendum to the DRHP" class="points"> Chartered Speed Limited_Addendum to the DRHP</a></td></tr>
</tbody></table>
"""


class Sebi(unittest.TestCase):
    def test_listing(self):
        items = parse_listing(SEBI_LISTING, "https://www.sebi.gov.in/")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["title"], "Razorpay Software Limited – UDRHP-I")
        self.assertEqual(items[0]["date"], "2026-12-03")
        self.assertEqual(len(items[0]["extra_pdfs"]), 1)

    def test_company_and_type(self):
        self.assertEqual(extract_company("Chartered Speed Limited_Addendum to the DRHP"),
                         "Chartered Speed Limited")
        self.assertEqual(extract_company("Sitaram Denims India Ltd - DRHP"), "Sitaram Denims India Ltd")
        self.assertEqual(classify_doc_type("Swaraj Green Power - UDRHP-1"), "UDRHP")
        self.assertEqual(classify_doc_type("X Limited - Addendum to the DRHP"), "ADDENDUM")
        self.assertEqual(classify_doc_type("X Limited - DRHP"), "DRHP")
        self.assertEqual(classify_doc_type("X Limited - RHP"), "RHP")

    def test_detail_pdf(self):
        html = ("<iframe src='../../../web/?file=https://www.sebi.gov.in/sebi_data/attachdocs/"
                "nov-2026/1795413857739.pdf' width='100%'></iframe>")
        self.assertEqual(find_pdf_on_detail(html),
                         "https://www.sebi.gov.in/sebi_data/attachdocs/nov-2026/1795413857739.pdf")


if __name__ == "__main__":
    unittest.main()
