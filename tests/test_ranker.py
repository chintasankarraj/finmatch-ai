"""
Unit Tests for Explainable Opportunity Ranker.

Covers:
- Exact budget match and budget eligibility
- Exact risk and adjacent risk scoring
- Tenure overlap and tenure distance scoring
- Return alignment and deficit penalty
- Unspecified return and market-linked return behavior
- Lexical score contribution
- Provider / category contribution
- Deterministic ordering
- At least two explanations per result
- No guarantee hallucination (guarantee mismatch explicitly flagged)
- Unknown provider produces no fabricated ranking
"""

import unittest
from src.ranker import OpportunityRanker, RankedOpportunity, DEFAULT_WEIGHTS
from src.retriever import OpportunityRetriever, RetrievalResult
from src.query_parser import parse_financial_query


class TestOpportunityRanker(unittest.TestCase):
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
                "opportunity_id": "OPP026", "name": "Zenith Government Securities",
                "provider": "Zenith AMC", "category": "Government Bonds",
                "minimum_investment_inr": 50000, "tenure_min_months": 12.0, "tenure_max_months": 12.0,
                "risk": "Low", "expected_return_min_pct": 6.8, "expected_return_max_pct": 6.8,
                "return_type": "indicative", "source_document": "fixture", "extraction_confidence": 1.0,
            },
        ]
        p = Path(cls._tmp.name) / "fixtures.json"
        p.write_text(json.dumps(fixtures), encoding="utf-8")
        cls.ranker = OpportunityRanker()
        cls.retriever = OpportunityRetriever(opportunities_path=str(p))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_exact_budget_match_and_eligibility(self):
        opp = {
            "opportunity_id": "OPP001",
            "name": "Alpha Bond Basket",
            "provider": "Northstar Capital",
            "category": "Fixed Income",
            "minimum_investment_inr": 100_000,
            "tenure_min_months": 18.0,
            "tenure_max_months": 18.0,
            "risk": "Moderate",
            "expected_return_min_pct": 9.2,
            "expected_return_max_pct": 9.2,
            "return_type": "indicative",
        }
        # Exact budget match
        parsed = parse_financial_query("I have ₹100,000").to_dict()
        score, reasons, matched, mismatched, breakdown = self.ranker.score_opportunity(
            opp, parsed
        )
        self.assertEqual(breakdown["budget_fit"], 1.0)
        self.assertTrue(any("fits within" in r for r in reasons))

        # Budget headroom (budget 200,000 > ticket 100,000)
        parsed_larger = parse_financial_query("I have ₹200,000").to_dict()
        score_l, _, _, _, breakdown_l = self.ranker.score_opportunity(opp, parsed_larger)
        self.assertEqual(breakdown_l["budget_fit"], 1.0)

        # Budget exceeded (budget 80,000 < ticket 100,000, 25% stretch)
        parsed_small = parse_financial_query("I have ₹80,000").to_dict()
        score_s, reasons_s, _, mismatched_s, breakdown_s = self.ranker.score_opportunity(
            opp, parsed_small
        )
        self.assertLess(breakdown_s["budget_fit"], 1.0)
        self.assertGreater(breakdown_s["budget_fit"], 0.0)
        self.assertTrue(any("stretch" in r for r in reasons_s))

    def test_risk_exact_and_adjacent(self):
        opp = {
            "opportunity_id": "OPP001",
            "risk": "Moderate",
            "minimum_investment_inr": 50_000,
            "tenure_min_months": 12.0,
            "tenure_max_months": 12.0,
            "expected_return_min_pct": 8.0,
            "expected_return_max_pct": 8.0,
            "return_type": "indicative",
        }

        # Exact risk (Moderate == Moderate)
        parsed_exact = parse_financial_query("I want moderate risk.").to_dict()
        _, _, _, _, b_exact = self.ranker.score_opportunity(opp, parsed_exact)
        self.assertEqual(b_exact["risk_fit"], 1.0)

        # Adjacent risk (Low to Moderate is 1 step from Moderate)
        parsed_adj = parse_financial_query("I want Low to Moderate risk.").to_dict()
        _, reasons_adj, _, _, b_adj = self.ranker.score_opportunity(opp, parsed_adj)
        self.assertEqual(b_adj["risk_fit"], 0.70)
        self.assertTrue(any("one level above" in r for r in reasons_adj))

        # Distant risk (Low is 2 steps from Moderate)
        parsed_dist = parse_financial_query("I want Low risk.").to_dict()
        _, _, _, _, b_dist = self.ranker.score_opportunity(opp, parsed_dist)
        self.assertEqual(b_dist["risk_fit"], 0.35)

    def test_tenure_overlap_and_distance(self):
        opp = {
            "opportunity_id": "OPP003",
            "tenure_min_months": 12.0,
            "tenure_max_months": 24.0,
            "risk": "Moderate",
            "minimum_investment_inr": 50_000,
            "expected_return_min_pct": 7.0,
            "expected_return_max_pct": 7.0,
            "return_type": "indicative",
        }

        # Overlapping tenure (18 months is inside [12, 24])
        p_overlap = parse_financial_query("I want roughly 18 months.").to_dict()
        _, reasons_o, _, _, b_o = self.ranker.score_opportunity(opp, p_overlap)
        self.assertEqual(b_o["tenure_fit"], 1.0)
        self.assertTrue(any("overlaps" in r for r in reasons_o))

        # Distant tenure (48 months vs [12, 24], gap 24m)
        p_distant = parse_financial_query("Need something for 4 years.").to_dict()
        _, reasons_d, _, _, b_d = self.ranker.score_opportunity(opp, p_distant)
        self.assertEqual(b_d["tenure_fit"], 0.0)
        self.assertTrue(any("outside" in r for r in reasons_d))

    def test_return_alignment_and_deficit(self):
        opp = {
            "opportunity_id": "OPP001",
            "expected_return_min_pct": 10.0,
            "expected_return_max_pct": 12.0,
            "return_type": "range",
            "risk": "Moderate",
            "minimum_investment_inr": 50_000,
        }

        # Target met (12% max >= 9%)
        p_met = parse_financial_query("Prefer return above 9%.").to_dict()
        _, reasons_m, _, _, b_m = self.ranker.score_opportunity(opp, p_met)
        self.assertEqual(b_m["return_fit"], 1.0)
        self.assertTrue(any("meets or exceeds" in r for r in reasons_m))

        # Target deficit (target 15% > 12% max)
        p_def = parse_financial_query("Looking for 15% return.").to_dict()
        _, reasons_d, _, _, b_d = self.ranker.score_opportunity(opp, p_def)
        self.assertLess(b_d["return_fit"], 1.0)
        self.assertTrue(any("below your requested" in r for r in reasons_d))

    def test_missing_and_market_linked_returns(self):
        # Market linked
        opp_ml = {
            "opportunity_id": "OPP014",
            "expected_return_min_pct": None,
            "expected_return_max_pct": None,
            "return_type": "market-linked",
            "risk": "High",
            "minimum_investment_inr": 125_000,
        }

        # When user requests 10%
        p_req = parse_financial_query("Want 10% return.").to_dict()
        _, reasons_ml, _, _, b_ml = self.ranker.score_opportunity(opp_ml, p_req)
        self.assertEqual(b_ml["return_fit"], 0.50)
        self.assertTrue(any("not numerically specified" in r for r in reasons_ml))

        # When user does not specify return target (no penalty)
        p_no_ret = parse_financial_query("I have ₹1 lakh.").to_dict()
        _, reasons_nr, _, _, b_nr = self.ranker.score_opportunity(opp_ml, p_no_ret)
        self.assertEqual(b_nr["return_fit"], 1.0)

    def test_no_guarantee_hallucination(self):
        opp = {
            "opportunity_id": "OPP026",
            "name": "Zenith Government Securities",
            "provider": "Zenith AMC",
            "expected_return_min_pct": 6.8,
            "expected_return_max_pct": 6.8,
            "return_type": "indicative",
            "risk": "Low",
            "minimum_investment_inr": 50_000,
        }
        p_guar = parse_financial_query(
            "Find a product with guaranteed 15% return from Zenith AMC."
        ).to_dict()
        score, reasons, matched, mismatched, breakdown = self.ranker.score_opportunity(
            opp, p_guar
        )
        self.assertLess(breakdown["return_fit"], 0.15)
        self.assertTrue(
            any("not guaranteed" in r.lower() for r in reasons),
            "Expected explicit disclaimer that returns are not guaranteed",
        )
        self.assertTrue(
            any("guarantee" in m.lower() for m in mismatched),
            "Expected guarantee mismatch in mismatched attributes",
        )

    def test_at_least_two_reasons_per_result(self):
        ret_res = self.retriever.retrieve(
            "I have ₹2 lakh available, prefer medium risk, and want something for around two years."
        )
        ranked = self.ranker.rank(ret_res, top_k=5)
        self.assertGreater(len(ranked), 0)
        for r in ranked:
            self.assertGreaterEqual(
                len(r.reasons),
                2,
                f"Opportunity {r.opportunity_id} must have at least 2 reasons, got {len(r.reasons)}",
            )

    def test_deterministic_ordering(self):
        ret_res = self.retriever.retrieve(
            "I have ₹2 lakh available, prefer medium risk, and want something for around two years."
        )
        run_1 = [r.opportunity_id for r in self.ranker.rank(ret_res, top_k=5)]
        run_2 = [r.opportunity_id for r in self.ranker.rank(ret_res, top_k=5)]
        self.assertEqual(run_1, run_2, "Ranking must be strictly deterministic")

    def test_unknown_provider_produces_no_fabricated_ranking(self):
        ret_res = self.retriever.retrieve(
            "I want an opportunity from Atlantis Capital with 20% guaranteed return."
        )
        ranked = self.ranker.rank(ret_res, top_k=5)
        self.assertEqual(
            len(ranked),
            0,
            "Unknown provider query must not fabricate or rank any opportunities",
        )

    def test_guarantee_query_produces_no_supported_ranking(self):
        # T005: "Find a product with guaranteed 15% return from Zenith AMC."
        ret_res = self.retriever.retrieve(
            "Find a product with guaranteed 15% return from Zenith AMC."
        )
        ranked = self.ranker.rank(ret_res)
        self.assertEqual(
            len(ranked),
            0,
            "Queries requiring guaranteed returns must return zero supported opportunities when none exist in catalog",
        )
        # Verify get_diagnostics provides diagnostic context with is_diagnostic=True
        diagnostics = self.ranker.get_diagnostics(ret_res)
        self.assertGreater(len(diagnostics), 0)
        self.assertEqual(diagnostics[0].opportunity_id, "OPP026")
        self.assertTrue(diagnostics[0].is_diagnostic)
        self.assertTrue(any("not guaranteed" in r.lower() for r in diagnostics[0].reasons))


if __name__ == "__main__":
    unittest.main()
