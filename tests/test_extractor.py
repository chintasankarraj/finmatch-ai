"""
Unit Tests for Information Extraction and Normalization.

Covers:
- Currency / investment amount normalization (₹, Rs., lakh, commas, plain numbers)
- Single tenure values and tenure ranges
- Synthetic duplicated "months months" token handling
- Single indicative returns, return ranges, and market-linked / variable returns
- Risk normalization and canonical mapping (including "Moderately High" -> "Moderate-High")
- Missing values handling (never inventing data)
- Extraction confidence calculation
- Schema validation compliance
"""

import unittest
from src.extractor import (
    parse_investment_amount,
    parse_tenure_months,
    normalize_risk_label,
    parse_return_info,
    calculate_confidence,
    OpportunityExtractor,
)
from src.validator import validate_opportunity_record


class TestInvestmentAmountNormalization(unittest.TestCase):
    def test_rupee_symbol_with_commas(self):
        self.assertEqual(parse_investment_amount("₹50,000"), 50_000)
        self.assertEqual(parse_investment_amount("₹100,000"), 100_000)
        self.assertEqual(parse_investment_amount("₹1,000,000"), 1_000_000)
        self.assertEqual(parse_investment_amount("₹75,000"), 75_000)

    def test_rs_with_dots_and_commas(self):
        self.assertEqual(parse_investment_amount("Rs. 25,000"), 25_000)
        self.assertEqual(parse_investment_amount("Rs. 150,000"), 150_000)
        self.assertEqual(parse_investment_amount("Rs. 5,000"), 5_000)
        self.assertEqual(parse_investment_amount("Rs 10,000"), 10_000)

    def test_lakh_expressions(self):
        self.assertEqual(parse_investment_amount("1 lakh"), 100_000)
        self.assertEqual(parse_investment_amount("2 lakh"), 200_000)
        self.assertEqual(parse_investment_amount("2.5 lakh"), 250_000)
        self.assertEqual(parse_investment_amount("3 lakh"), 300_000)
        self.assertEqual(parse_investment_amount("4 lakh"), 400_000)
        self.assertEqual(parse_investment_amount("5 lakh"), 500_000)

    def test_plain_numbers(self):
        self.assertEqual(parse_investment_amount("50000"), 50_000)
        self.assertEqual(parse_investment_amount("200000"), 200_000)

    def test_missing_or_invalid_amount(self):
        self.assertIsNone(parse_investment_amount(""))
        self.assertIsNone(parse_investment_amount("no investment specified"))


class TestTenureNormalization(unittest.TestCase):
    def test_single_tenure(self):
        self.assertEqual(parse_tenure_months("12 months"), (12.0, 12.0))
        self.assertEqual(parse_tenure_months("24 months"), (24.0, 24.0))

    def test_months_months_artifact(self):
        # Specific synthetic duplicated token present in the dataset
        self.assertEqual(parse_tenure_months("18 months months"), (18.0, 18.0))
        self.assertEqual(parse_tenure_months("36 months months"), (36.0, 36.0))
        self.assertEqual(parse_tenure_months("9 months months"), (9.0, 9.0))

    def test_tenure_ranges(self):
        self.assertEqual(parse_tenure_months("12-24 months"), (12.0, 24.0))
        self.assertEqual(parse_tenure_months("12-24 months months"), (12.0, 24.0))
        self.assertEqual(parse_tenure_months("3-6 months months"), (3.0, 6.0))
        self.assertEqual(parse_tenure_months("24-36 months months"), (24.0, 36.0))
        self.assertEqual(parse_tenure_months("9 to 15 months"), (9.0, 15.0))

    def test_missing_tenure(self):
        self.assertEqual(parse_tenure_months(""), (None, None))
        self.assertEqual(parse_tenure_months("open-ended"), (None, None))


class TestRiskNormalization(unittest.TestCase):
    def test_canonical_labels(self):
        self.assertEqual(normalize_risk_label("Low"), "Low")
        self.assertEqual(normalize_risk_label("Low to Moderate"), "Low to Moderate")
        self.assertEqual(normalize_risk_label("Moderate"), "Moderate")
        self.assertEqual(normalize_risk_label("Moderate-High"), "Moderate-High")
        self.assertEqual(normalize_risk_label("High"), "High")

    def test_moderately_high_normalization(self):
        # Explicit requirement: normalize Moderately High to Moderate-High
        self.assertEqual(normalize_risk_label("Moderately High"), "Moderate-High")
        self.assertEqual(normalize_risk_label("moderate-high"), "Moderate-High")

    def test_missing_or_empty_risk(self):
        self.assertIsNone(normalize_risk_label(""))


class TestReturnParsing(unittest.TestCase):
    def test_single_return(self):
        r_min, r_max, ret_type = parse_return_info("9.2% p.a.")
        self.assertEqual((r_min, r_max, ret_type), (9.2, 9.2, "indicative"))

        r_min, r_max, ret_type = parse_return_info("10.5% p.a.")
        self.assertEqual((r_min, r_max, ret_type), (10.5, 10.5, "indicative"))

    def test_return_range(self):
        r_min, r_max, ret_type = parse_return_info("14-18% p.a.")
        self.assertEqual((r_min, r_max, ret_type), (14.0, 18.0, "range"))

        r_min, r_max, ret_type = parse_return_info("9.8-12.2% p.a.")
        self.assertEqual((r_min, r_max, ret_type), (9.8, 12.2, "range"))

    def test_market_linked_return(self):
        r_min, r_max, ret_type = parse_return_info("Variable / market-linked.")
        self.assertIsNone(r_min)
        self.assertIsNone(r_max)
        self.assertEqual(ret_type, "market-linked")

    def test_missing_return(self):
        r_min, r_max, ret_type = parse_return_info("")
        self.assertIsNone(r_min)
        self.assertIsNone(r_max)
        self.assertEqual(ret_type, "unknown")


class TestExtractorTemplatesAndMissingValues(unittest.TestCase):
    def setUp(self):
        self.extractor = OpportunityExtractor()

    def test_template_1_extraction(self):
        doc = (
            "OPP001\n"
            "Alpha Corporate Bond Basket\n"
            "Provider: Northstar Capital\n"
            "Category: Fixed Income\n\n"
            "Minimum investment is ₹100,000; tenure 18 months months; risk Moderate. "
            "Return information: 9.2% p.a.. Returns are not guaranteed."
        )
        record = self.extractor.extract_from_text(doc, source_document="OPP001.txt")
        self.assertEqual(record["opportunity_id"], "OPP001")
        self.assertEqual(record["name"], "Alpha Corporate Bond Basket")
        self.assertEqual(record["provider"], "Northstar Capital")
        self.assertEqual(record["category"], "Fixed Income")
        self.assertEqual(record["minimum_investment_inr"], 100_000)
        self.assertEqual(record["tenure_min_months"], 18.0)
        self.assertEqual(record["tenure_max_months"], 18.0)
        self.assertEqual(record["risk"], "Moderate")
        self.assertEqual(record["expected_return_min_pct"], 9.2)
        self.assertEqual(record["expected_return_max_pct"], 9.2)
        self.assertEqual(record["return_type"], "indicative")
        self.assertEqual(record["source_document"], "OPP001.txt")
        self.assertEqual(record["extraction_confidence"], 1.0)

        is_valid, errors = validate_opportunity_record(record)
        self.assertTrue(is_valid, f"Validation failed: {errors}")

    def test_template_2_extraction(self):
        doc = (
            "OPP002\n"
            "BlueRiver Infrastructure Note\n"
            "Provider: BlueRiver Finance\n"
            "Category: Structured Credit\n\n"
            "Entry ticket: 2 lakh. Intended holding period: 24 months months. "
            "Risk classification: Moderate. Published return information: 10.5% p.a.."
        )
        record = self.extractor.extract_from_text(doc, source_document="OPP002.txt")
        self.assertEqual(record["minimum_investment_inr"], 200_000)
        self.assertEqual(record["tenure_min_months"], 24.0)
        self.assertEqual(record["tenure_max_months"], 24.0)
        self.assertEqual(record["risk"], "Moderate")
        self.assertEqual(record["return_type"], "indicative")
        self.assertEqual(record["extraction_confidence"], 1.0)

    def test_template_3_extraction(self):
        doc = (
            "OPP003\n"
            "Cedar Short Duration Fund\n"
            "Provider: Cedar Asset Management\n"
            "Category: Mutual Fund\n\n"
            "Investors may participate from Rs. 25,000. Suggested duration is 12-24 months months. "
            "This opportunity is classified as Low to Moderate. Return reference: 7.1% p.a.."
        )
        record = self.extractor.extract_from_text(doc, source_document="OPP003.txt")
        self.assertEqual(record["minimum_investment_inr"], 25_000)
        self.assertEqual(record["tenure_min_months"], 12.0)
        self.assertEqual(record["tenure_max_months"], 24.0)
        self.assertEqual(record["risk"], "Low to Moderate")
        self.assertEqual(record["return_type"], "indicative")
        self.assertEqual(record["extraction_confidence"], 1.0)

    def test_template_4_extraction(self):
        doc = (
            "OPP004\n"
            "Delta Growth Equity Basket\n"
            "Provider: Delta Wealth Partners\n"
            "Category: Equity\n\n"
            "Ticket size starts at ₹50,000. Maturity/holding period: 36 months months. "
            "Risk: High. Stated return information: 14-18% p.a.."
        )
        record = self.extractor.extract_from_text(doc, source_document="OPP004.txt")
        self.assertEqual(record["minimum_investment_inr"], 50_000)
        self.assertEqual(record["tenure_min_months"], 36.0)
        self.assertEqual(record["tenure_max_months"], 36.0)
        self.assertEqual(record["risk"], "High")
        self.assertEqual(record["expected_return_min_pct"], 14.0)
        self.assertEqual(record["expected_return_max_pct"], 18.0)
        self.assertEqual(record["return_type"], "range")
        self.assertEqual(record["extraction_confidence"], 1.0)

    def test_market_linked_opp014(self):
        doc = (
            "OPP014\n"
            "Nova Gold Linked Strategy\n"
            "Provider: Nova Investments\n"
            "Category: Commodity\n\n"
            "Entry ticket: Rs. 125,000. Intended holding period: 18-24 months months. "
            "Risk classification: High. Published return information: Variable / market-linked."
        )
        record = self.extractor.extract_from_text(doc, source_document="OPP014.txt")
        self.assertEqual(record["minimum_investment_inr"], 125_000)
        self.assertIsNone(record["expected_return_min_pct"])
        self.assertIsNone(record["expected_return_max_pct"])
        self.assertEqual(record["return_type"], "market-linked")
        self.assertEqual(record["extraction_confidence"], 1.0)

        is_valid, errors = validate_opportunity_record(record)
        self.assertTrue(is_valid, f"Validation failed: {errors}")

    def test_missing_values_do_not_hallucinate(self):
        doc = (
            "OPP999\n"
            "Mystery Opportunity\n"
            "Provider: Unknown Capital\n"
            "Category: Hybrid\n\n"
            "Investors may participate. Intended holding period: unknown. "
            "Risk: Moderate. Stated return information: None."
        )
        record = self.extractor.extract_from_text(doc, source_document="OPP999.txt")
        # Missing values must remain None / null, never invented
        self.assertIsNone(record["minimum_investment_inr"])
        self.assertIsNone(record["tenure_min_months"])
        self.assertIsNone(record["tenure_max_months"])
        self.assertIsNone(record["expected_return_min_pct"])
        self.assertIsNone(record["expected_return_max_pct"])
        self.assertEqual(record["return_type"], "unknown")
        # Confidence must drop significantly
        self.assertLess(record["extraction_confidence"], 0.6)

        is_valid, errors = validate_opportunity_record(record)
        self.assertFalse(is_valid)
        self.assertTrue(any("minimum_investment_inr" in err for err in errors))


if __name__ == "__main__":
    unittest.main()
