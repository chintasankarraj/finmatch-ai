"""
Unit Tests for Query Parser and Candidate Retrieval.

Covers:
- Rupee amount extraction (₹, Rs., rupees, plain numbers)
- Lakh amount normalization
- Years to months conversion
- Approximate tenure window detection
- Risk preference normalization (Low, Moderate, High, conservative)
- Provider extraction (known catalog providers)
- Category extraction
- Requested return extraction and operators
- Guaranteed return detection
- Unspecified fields remaining None
- Unknown provider detection and unsupported constraint status
- Conflicting / unsupported requirement handling
- Near-match retrieval behavior
"""

import unittest
from src.query_parser import parse_financial_query, ParsedQuery
from src.retriever import OpportunityRetriever


class TestQueryParser(unittest.TestCase):
    def test_rupee_amount_formats(self):
        # Symbol with commas
        p1 = parse_financial_query("I have ₹50,000 to invest.")
        self.assertEqual(p1.budget_inr, 50_000)

        p2 = parse_financial_query("Available funds: ₹100,000")
        self.assertEqual(p2.budget_inr, 100_000)

        # Rs. notation
        p3 = parse_financial_query("Parking Rs. 25,000 for a few months.")
        self.assertEqual(p3.budget_inr, 25_000)

        # Rupees word
        p4 = parse_financial_query("I have 200000 rupees available.")
        self.assertEqual(p4.budget_inr, 200_000)

        # Plain 5+ digit number
        p5 = parse_financial_query("I can invest 300000 into a fund.")
        self.assertEqual(p5.budget_inr, 300_000)

    def test_lakh_amount_normalization(self):
        p1 = parse_financial_query("I have ₹2 lakh available.")
        self.assertEqual(p1.budget_inr, 200_000)

        p2 = parse_financial_query("Budget is 1 lakh.")
        self.assertEqual(p2.budget_inr, 100_000)

        p3 = parse_financial_query("I have ₹2.5 lakh.")
        self.assertEqual(p3.budget_inr, 250_000)

        p4 = parse_financial_query("Invest up to 5 lakh.")
        self.assertEqual(p4.budget_inr, 500_000)

    def test_years_to_months_conversion(self):
        # 1 year -> 12 months
        p1 = parse_financial_query("Need an investment for 1 year.")
        self.assertEqual(p1.tenure_target_months, 12.0)
        self.assertEqual(p1.tenure_min_months, 12.0)
        self.assertEqual(p1.tenure_max_months, 12.0)

        # 2 years -> 24 months
        p2 = parse_financial_query("Looking for something for 2 years.")
        self.assertEqual(p2.tenure_target_months, 24.0)

        # Word number: "two years"
        p3 = parse_financial_query("Want something for two years.")
        self.assertEqual(p3.tenure_target_months, 24.0)

    def test_approximate_tenure(self):
        # "around 2 years"
        p1 = parse_financial_query("I want an option for around 2 years.")
        self.assertTrue(p1.is_approximate_tenure)
        self.assertEqual(p1.tenure_target_months, 24.0)
        self.assertLessEqual(p1.tenure_min_months, 24.0)
        self.assertGreaterEqual(p1.tenure_max_months, 24.0)

        # "roughly 18 months"
        p2 = parse_financial_query("Hold for roughly 18 months.")
        self.assertTrue(p2.is_approximate_tenure)
        self.assertEqual(p2.tenure_target_months, 18.0)

    def test_tenure_ranges(self):
        # "3 to 5 years" -> 36 to 60 months
        p1 = parse_financial_query("I can stay invested for 3 to 5 years.")
        self.assertEqual(p1.tenure_min_months, 36.0)
        self.assertEqual(p1.tenure_max_months, 60.0)

        # "6 to 12 months"
        p2 = parse_financial_query("Looking for 6 to 12 months duration.")
        self.assertEqual(p2.tenure_min_months, 6.0)
        self.assertEqual(p2.tenure_max_months, 12.0)

        # "at least 3 years" -> min 36 months, open max
        p3 = parse_financial_query("Want at least 3 years.")
        self.assertEqual(p3.tenure_min_months, 36.0)
        self.assertIsNone(p3.tenure_max_months)

    def test_risk_extraction(self):
        self.assertEqual(
            parse_financial_query("I prefer low risk.").risk_preference, "Low"
        )
        self.assertEqual(
            parse_financial_query("Need a conservative option.").risk_preference,
            "Low",
        )
        self.assertEqual(
            parse_financial_query("Medium risk is fine.").risk_preference, "Moderate"
        )
        self.assertEqual(
            parse_financial_query("I want moderate risk.").risk_preference,
            "Moderate",
        )
        self.assertEqual(
            parse_financial_query("Moderately high risk option.").risk_preference,
            "Moderate-High",
        )
        self.assertEqual(
            parse_financial_query("High risk is acceptable.").risk_preference,
            "High",
        )

    def test_provider_extraction(self):
        # Known provider
        p1 = parse_financial_query("Show me options from Northstar Capital.")
        self.assertEqual(p1.provider, "Northstar Capital")
        self.assertTrue(p1.is_provider_known)

        p2 = parse_financial_query("Find products by Zenith AMC.")
        self.assertEqual(p2.provider, "Zenith AMC")
        self.assertTrue(p2.is_provider_known)

    def test_unknown_provider_detection(self):
        # Unknown provider not in dataset
        p = parse_financial_query(
            "I want an opportunity from Atlantis Capital with high return."
        )
        self.assertEqual(p.provider, "Atlantis Capital")
        self.assertFalse(p.is_provider_known)

    def test_category_extraction(self):
        p1 = parse_financial_query("Looking for Fixed Income options.")
        self.assertEqual(p1.category, "Fixed Income")

        p2 = parse_financial_query("Show me Mutual Fund products.")
        self.assertEqual(p2.category, "Mutual Fund")

    def test_requested_return_extraction(self):
        p1 = parse_financial_query("Prefer a return above 9%.")
        self.assertEqual(p1.desired_return_pct, 9.0)
        self.assertEqual(p1.return_operator, ">=")

        p2 = parse_financial_query("Return close to 10%.")
        self.assertEqual(p2.desired_return_pct, 10.0)
        self.assertEqual(p2.return_operator, "close_to")

    def test_guaranteed_return_detection(self):
        p1 = parse_financial_query(
            "Find a product with guaranteed 15% return from Zenith AMC."
        )
        self.assertTrue(p1.requires_guarantee)
        self.assertEqual(p1.desired_return_pct, 15.0)

        p2 = parse_financial_query("I want an assured return option.")
        self.assertTrue(p2.requires_guarantee)

        p3 = parse_financial_query("Looking for indicative return of 10%.")
        self.assertFalse(p3.requires_guarantee)

    def test_unspecified_fields_remain_none(self):
        p = parse_financial_query("I want something from Northstar Capital.")
        self.assertEqual(p.provider, "Northstar Capital")
        self.assertIsNone(p.budget_inr)
        self.assertIsNone(p.risk_preference)
        self.assertIsNone(p.tenure_target_months)
        self.assertIsNone(p.tenure_min_months)
        self.assertIsNone(p.desired_return_pct)
        self.assertFalse(p.requires_guarantee)
        self.assertIsNone(p.category)


class TestCandidateRetriever(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import json, tempfile
        from pathlib import Path
        cls._tmp = tempfile.TemporaryDirectory()
        fixtures = [
            {
                "opportunity_id": "OPP001", "name": "Alpha Corporate Bond Basket",
                "provider": "Northstar Capital", "category": "Fixed Income",
                "minimum_investment_inr": 100000, "tenure_min_months": 18.0, "tenure_max_months": 18.0,
                "risk": "Moderate", "expected_return_min_pct": 9.2, "expected_return_max_pct": 9.2,
                "return_type": "indicative", "source_document": "fixture", "extraction_confidence": 1.0,
            },
            {
                "opportunity_id": "OPP002", "name": "BlueRiver Infrastructure Note",
                "provider": "BlueRiver Finance", "category": "Structured Credit",
                "minimum_investment_inr": 200000, "tenure_min_months": 24.0, "tenure_max_months": 24.0,
                "risk": "Moderate", "expected_return_min_pct": 10.5, "expected_return_max_pct": 10.5,
                "return_type": "indicative", "source_document": "fixture", "extraction_confidence": 1.0,
            },
            {
                "opportunity_id": "OPP003", "name": "Cedar Short Duration Fund",
                "provider": "Cedar Asset Management", "category": "Mutual Fund",
                "minimum_investment_inr": 25000, "tenure_min_months": 12.0, "tenure_max_months": 24.0,
                "risk": "Low to Moderate", "expected_return_min_pct": 7.1, "expected_return_max_pct": 7.1,
                "return_type": "indicative", "source_document": "fixture", "extraction_confidence": 1.0,
            },
            {
                "opportunity_id": "OPP026", "name": "Zenith Government Securities",
                "provider": "Zenith AMC", "category": "Government Bonds",
                "minimum_investment_inr": 50000, "tenure_min_months": 12.0, "tenure_max_months": 12.0,
                "risk": "Low", "expected_return_min_pct": 6.8, "expected_return_max_pct": 6.8,
                "return_type": "indicative", "source_document": "fixture", "extraction_confidence": 1.0,
            },
        ]
        p = Path(cls._tmp.name) / "fixtures.json"
        p.write_text(json.dumps(fixtures), encoding="utf-8")
        cls.retriever = OpportunityRetriever(opportunities_path=str(p))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_normal_retrieval(self):
        # T001
        res = self.retriever.retrieve(
            "I have 200000 rupees, medium risk and want around 2 years."
        )
        self.assertTrue(res.is_exact_match_found)
        self.assertIn("OPP001", res.candidate_opportunity_ids)
        self.assertIn("OPP002", res.candidate_opportunity_ids)
        self.assertEqual(len(res.unsupported_constraints), 0)

    def test_conflict_retrieval_northstar(self):
        # T004: Ticket size disparity
        res = self.retriever.retrieve(
            "Show me options from Northstar Capital for ₹2 lakh."
        )
        self.assertIn("OPP001", res.candidate_opportunity_ids)
        self.assertTrue(len(res.conflict_notes) > 0)
        self.assertTrue(
            any("ticket" in note.lower() for note in res.conflict_notes)
        )

    def test_unsupported_guarantee_zenith(self):
        # T005: Guaranteed 15% from Zenith AMC
        res = self.retriever.retrieve(
            "Find a product with guaranteed 15% return from Zenith AMC."
        )
        self.assertFalse(res.is_exact_match_found)
        self.assertTrue(len(res.unsupported_constraints) > 0)
        self.assertTrue(
            any("guaranteed" in note.lower() for note in res.unsupported_constraints)
        )
        # OPP026 is Zenith Government Securities
        self.assertIn("OPP026", res.candidate_opportunity_ids)
        mismatches = res.constraint_mismatches.get("OPP026", [])
        self.assertTrue(
            any("guarantee" in m.lower() for m in mismatches)
        )

    def test_near_match_retrieval(self):
        # T006: ₹25,000, low risk, 2 years
        res = self.retriever.retrieve(
            "I have ₹25,000 and want a low-risk investment for 2 years."
        )
        self.assertFalse(res.is_exact_match_found)
        # OPP003 should be returned as top near-match (ticket ₹25k, 12-24m, but Low to Moderate risk)
        self.assertIn("OPP003", res.candidate_opportunity_ids)
        mismatches = res.constraint_mismatches.get("OPP003", [])
        self.assertTrue(
            any("risk" in m.lower() for m in mismatches),
            "Expected risk mismatch to be recorded for near-match candidate",
        )

    def test_unknown_provider_retrieval(self):
        # T007: Atlantis Capital
        res = self.retriever.retrieve(
            "I want an opportunity from Atlantis Capital with 20% guaranteed return."
        )
        self.assertFalse(res.is_exact_match_found)
        self.assertEqual(len(res.candidate_opportunity_ids), 0)
        self.assertTrue(
            any("atlantis capital" in note.lower() for note in res.unsupported_constraints)
        )


if __name__ == "__main__":
    unittest.main()
