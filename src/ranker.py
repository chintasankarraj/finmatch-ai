"""
Explainable Multi-Factor Opportunity Ranker.

Ranks candidate opportunities using an interpretable, mathematically grounded,
multi-criteria scoring model balancing budget headroom, ordinal risk proximity,
tenure interval overlap, return targets, and lexical relevance.

Produces human-readable, evidence-traceable explanations for every ranked result
without hallucinations or external black-box models.
"""

from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, field, asdict
from pathlib import Path

from src.retriever import RetrievalResult, RISK_ORDINAL

# Default multi-factor weights (Total = 1.00 / 100%)
# Documented clearly for transparency and adaptability in technical review
DEFAULT_WEIGHTS = {
    "budget": 0.25,           # Budget headroom & compatibility (25%)
    "risk": 0.20,             # Ordinal risk distance (20%)
    "tenure": 0.20,           # Holding horizon interval overlap & proximity (20%)
    "return": 0.15,           # Expected return target achievement (15%)
    "lexical": 0.10,          # Keyword / query token lexical overlap (10%)
    "provider_category": 0.10 # Explicit provider / category alignment (10%)
}


@dataclass
class RankedOpportunity:
    """Standardized explanation-rich ranked opportunity record."""

    opportunity_id: str
    name: str
    score: float
    matched_attributes: List[str]
    mismatched_attributes: List[str]
    reasons: List[str]
    source_document: str
    supporting_evidence: Dict[str, Any]
    score_breakdown: Dict[str, float] = field(default_factory=dict)
    is_diagnostic: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class OpportunityRanker:
    """
    Ranks candidate opportunities using deterministic, multi-factor scoring.
    """

    def __init__(self, weights: Optional[Dict[str, float]] = None):
        self.weights = weights or DEFAULT_WEIGHTS.copy()
        # Normalize weights to sum to 1.0
        total_w = sum(self.weights.values())
        if total_w > 0:
            self.weights = {k: v / total_w for k, v in self.weights.items()}

    def score_opportunity(
        self,
        opp: Dict[str, Any],
        parsed: Dict[str, Any],
        lexical_similarity: float = 0.0,
    ) -> Tuple[float, List[str], List[str], List[str], Dict[str, float]]:
        """
        Computes composite multi-factor suitability score and generates
        factual, ground-truth grounded explanation reasons.

        Returns:
            (total_score, reasons, matched_attributes, mismatched_attributes, score_breakdown)
        """
        reasons: List[str] = []
        matched: List[str] = []
        mismatched: List[str] = []

        # -------------------------------------------------------------
        # 1. Budget Fit (25%)
        # -------------------------------------------------------------
        b_score = 1.0
        query_budget = parsed.get("budget_inr")
        opp_ticket = opp.get("minimum_investment_inr", 0)

        if query_budget is not None:
            if opp_ticket <= query_budget:
                b_score = 1.0
                reasons.append(
                    f"Minimum investment of ₹{opp_ticket:,} fits within your ₹{query_budget:,} budget."
                )
                matched.append(f"Budget: ₹{opp_ticket:,} <= ₹{query_budget:,}")
            else:
                diff = opp_ticket - query_budget
                stretch_ratio = (diff / query_budget) if query_budget > 0 else 999.0
                if stretch_ratio <= 0.50:
                    # Graded partial credit for near-budget stretches up to 50%
                    b_score = max(0.0, 1.0 - 1.5 * stretch_ratio)
                    reasons.append(
                        f"Minimum investment of ₹{opp_ticket:,} exceeds your ₹{query_budget:,} budget "
                        f"by ₹{diff:,} (+{stretch_ratio*100:.0f}% stretch)."
                    )
                    mismatched.append(
                        f"Budget near-match: ₹{opp_ticket:,} (+{stretch_ratio*100:.0f}%)"
                    )
                else:
                    b_score = 0.0
                    reasons.append(
                        f"Minimum investment of ₹{opp_ticket:,} significantly exceeds your ₹{query_budget:,} budget."
                    )
                    mismatched.append(f"Budget mismatch: ₹{opp_ticket:,} > ₹{query_budget:,}")
        else:
            reasons.append("Budget was not specified; full budget suitability granted.")

        # -------------------------------------------------------------
        # 2. Risk Fit (20%)
        # -------------------------------------------------------------
        r_score = 1.0
        query_risk = parsed.get("risk_preference")
        opp_risk = opp.get("risk", "Moderate")

        if query_risk:
            q_num = RISK_ORDINAL.get(query_risk, 3)
            o_num = RISK_ORDINAL.get(opp_risk, 3)
            diff = abs(o_num - q_num)

            if diff == 0:
                r_score = 1.0
                reasons.append(
                    f"Risk profile is '{opp_risk}', exactly matching your requested '{query_risk}' risk preference."
                )
                matched.append(f"Risk: '{opp_risk}' (exact match)")
            elif diff == 1:
                r_score = 0.70
                if o_num > q_num:
                    reasons.append(
                        f"Risk is '{opp_risk}', one level above your requested '{query_risk}' risk."
                    )
                else:
                    reasons.append(
                        f"Risk is '{opp_risk}', one level below (more conservative than) your requested '{query_risk}' risk."
                    )
                mismatched.append(f"Risk near-match: '{opp_risk}' vs requested '{query_risk}'")
            elif diff == 2:
                r_score = 0.35
                reasons.append(
                    f"Risk is '{opp_risk}', two levels away from your requested '{query_risk}' risk."
                )
                mismatched.append(f"Risk mismatch: '{opp_risk}' vs requested '{query_risk}'")
            else:
                r_score = 0.0
                reasons.append(
                    f"Risk is '{opp_risk}', substantially divergent from your requested '{query_risk}' risk."
                )
                mismatched.append(f"Risk mismatch: '{opp_risk}' vs requested '{query_risk}'")
        else:
            reasons.append(f"Risk is '{opp_risk}'; evaluated neutrally as no risk constraint was specified.")

        # -------------------------------------------------------------
        # 3. Tenure Fit (20%)
        # -------------------------------------------------------------
        t_score = 1.0
        o_min = opp.get("tenure_min_months") or 0.0
        o_max = opp.get("tenure_max_months") or 999.0
        o_ten_str = f"{o_min:.0f}–{o_max:.0f} months" if o_min != o_max else f"{o_min:.0f} months"

        q_min = parsed.get("tenure_min_months")
        q_max = parsed.get("tenure_max_months") or 999.0

        if q_min is not None:
            if q_max != 999.0 and q_min != q_max:
                q_ten_str = f"{q_min:.0f}–{q_max:.0f} months"
            elif q_max == q_min:
                q_ten_str = f"{q_min:.0f} months"
            else:
                q_ten_str = f"at least {q_min:.0f} months"

            overlap_start = max(o_min, q_min)
            overlap_end = min(o_max, q_max)

            if overlap_start <= overlap_end:
                t_score = 1.0
                reasons.append(
                    f"Tenure of {o_ten_str} overlaps your requested {q_ten_str} horizon."
                )
                matched.append(f"Tenure: {o_ten_str} overlaps {q_ten_str}")
            else:
                gap = max(0.0, o_min - q_max, q_min - o_max)
                t_score = max(0.0, 1.0 - (gap / 12.0))
                reasons.append(
                    f"Tenure of {o_ten_str} lies outside your requested {q_ten_str} horizon (gap: {gap:.0f} months)."
                )
                mismatched.append(f"Tenure mismatch: {o_ten_str} vs {q_ten_str}")
        else:
            reasons.append(f"Tenure is {o_ten_str}; evaluated neutrally as no duration was specified.")

        # -------------------------------------------------------------
        # 4. Expected Return & Guarantee Safety (15%)
        # -------------------------------------------------------------
        ret_score = 1.0
        target_ret = parsed.get("desired_return_pct")
        rtype = opp.get("return_type", "indicative")
        r_min = opp.get("expected_return_min_pct")
        r_max = opp.get("expected_return_max_pct")

        if target_ret is not None:
            if rtype == "market-linked":
                c1 = opp.get("cagr_1y_pct")
                c3 = opp.get("cagr_3y_pct")
                c5 = opp.get("cagr_5y_pct")
                ref = c1 if c1 is not None else (c3 if c3 is not None else c5)
                if ref is not None:
                    if target_ret <= 0 or float(ref) >= target_ret:
                        ret_score = 0.85
                        reasons.append(f"Trailing historical return ({ref}% CAGR) meets {target_ret}% target; market-linked and not guaranteed.")
                        matched.append(f"Trailing CAGR: {ref}% >= {target_ret}%")
                    else:
                        ret_score = max(0.2, 0.85 * (max(0.0, float(ref)) / max(0.01, target_ret)))
                        reasons.append(f"Trailing historical return ({ref}% CAGR) is below {target_ret}% target (market-linked, variable).")
                        mismatched.append(f"Trailing CAGR: {ref}% < {target_ret}%")
                else:
                    ret_score = 0.50
                    reasons.append(
                        "Return information is not numerically specified in the source document (market-linked / variable)."
                    )
                    mismatched.append("Return: market-linked (variable, no fixed rate)")
            else:
                if r_max is not None and r_max >= target_ret:
                    ret_score = 1.0
                    reasons.append(
                        f"Indicative return of {r_max}% p.a. meets or exceeds your requested {target_ret}% target; "
                        "the source does not describe this as guaranteed."
                    )
                    matched.append(f"Return: {r_max}% p.a. >= requested {target_ret}%")
                else:
                    deficit = (target_ret - r_max) if r_max is not None else target_ret
                    ratio = (deficit / target_ret) if target_ret > 0 else 1.0
                    ret_score = max(0.0, 1.0 - ratio * 1.5)
                    reasons.append(
                        f"Indicative return of {r_max}% p.a. is below your requested {target_ret}% target; "
                        "the source does not describe this as guaranteed."
                    )
                    mismatched.append(f"Return: {r_max}% p.a. < requested {target_ret}%")
        else:
            if rtype == "market-linked":
                reasons.append("Return is market-linked (variable).")
            elif r_min == r_max:
                reasons.append(
                    f"Indicative return is {r_min}% p.a.; the source does not describe this as guaranteed."
                )
            else:
                reasons.append(
                    f"Indicative return is {r_min}–{r_max}% p.a.; the source does not describe this as guaranteed."
                )

        # Guarantee compliance penalty on return sub-score
        if parsed.get("requires_guarantee"):
            ret_score = 0.0
            reasons.append(
                "Source document explicitly states returns are not guaranteed, conflicting with your guarantee requirement."
            )
            mismatched.append("Guarantee: Requested guarantee is completely unsupported by source document")

        # -------------------------------------------------------------
        # 5. Lexical Relevance (10%)
        # -------------------------------------------------------------
        free_terms = parsed.get("free_text_terms", [])
        if free_terms:
            lex_score = min(1.0, lexical_similarity * 2.5)
        else:
            lex_score = 1.0

        # -------------------------------------------------------------
        # 6. Provider & Category Alignment (10%)
        # -------------------------------------------------------------
        pc_score = 1.0
        pc_components = []
        req_prov = parsed.get("provider")
        req_cat = parsed.get("category")

        if req_prov:
            if opp.get("provider", "").lower() == req_prov.lower():
                pc_components.append(1.0)
                reasons.append(f"Offered by your requested provider: '{opp.get('provider')}'.")
                matched.append(f"Provider: '{opp.get('provider')}'")
            else:
                pc_components.append(0.0)
                mismatched.append(f"Provider: '{opp.get('provider')}' != requested '{req_prov}'")

        if req_cat:
            if opp.get("category", "").lower() == req_cat.lower():
                pc_components.append(1.0)
                reasons.append(f"Asset category matches your preference: '{opp.get('category')}'.")
                matched.append(f"Category: '{opp.get('category')}'")
            else:
                pc_components.append(0.0)
                mismatched.append(f"Category: '{opp.get('category')}' != requested '{req_cat}'")

        if pc_components:
            pc_score = sum(pc_components) / len(pc_components)

        # Calculate base composite score (0 to 100)
        base_score = 100.0 * (
            self.weights["budget"] * b_score
            + self.weights["risk"] * r_score
            + self.weights["tenure"] * t_score
            + self.weights["return"] * ret_score
            + self.weights["lexical"] * lex_score
            + self.weights["provider_category"] * pc_score
        )

        # Hard guardrail penalty: if user demanded a guaranteed return,
        # apply a 50% safety discount to signal this is a compromised/unsupported option
        if parsed.get("requires_guarantee"):
            total_score = base_score * 0.50
            reasons.append(
                "Overall suitability score reflects a 50% safety penalty because guaranteed returns are not offered."
            )
        else:
            total_score = base_score

        breakdown = {
            "budget_fit": round(b_score, 4),
            "risk_fit": round(r_score, 4),
            "tenure_fit": round(t_score, 4),
            "return_fit": round(ret_score, 4),
            "lexical_fit": round(lex_score, 4),
            "provider_category_fit": round(pc_score, 4),
        }

        return round(total_score, 2), reasons, matched, mismatched, breakdown

    def rank(
        self,
        retrieval_result: RetrievalResult,
        top_k: int = 5,
        lexical_scorer=None,
    ) -> List[RankedOpportunity]:
        """
        Ranks candidate opportunities into an ordered list of RankedOpportunity objects.
        Returns empty list if query requires guaranteed return or provider is unknown.
        """
        # Hard safety guardrail: if unknown provider or zero candidates retrieved
        if not retrieval_result.candidate_records:
            return []

        parsed = retrieval_result.parsed_constraints

        # Guarantee safety rule: The catalog contains no guaranteed-return opportunity.
        # Queries requiring a guarantee must NOT produce supported recommendations.
        if parsed.get("requires_guarantee"):
            return []

        ranked_items: List[RankedOpportunity] = []

        for idx, opp in enumerate(retrieval_result.candidate_records):
            lex_score = 0.0
            if lexical_scorer:
                q_tokens = parsed.get("free_text_terms", [])
                lex_score = lexical_scorer(q_tokens, opp.get("opportunity_id"))

            score, reasons, matched, mismatched, breakdown = self.score_opportunity(
                opp, parsed, lex_score
            )

            supporting_evidence = {
                "minimum_investment_inr": opp.get("minimum_investment_inr"),
                "tenure_min_months": opp.get("tenure_min_months"),
                "tenure_max_months": opp.get("tenure_max_months"),
                "risk": opp.get("risk"),
                "expected_return_min_pct": opp.get("expected_return_min_pct"),
                "expected_return_max_pct": opp.get("expected_return_max_pct"),
                "return_type": opp.get("return_type"),
                "provider": opp.get("provider"),
                "category": opp.get("category"),
            }

            ranked_items.append(
                RankedOpportunity(
                    opportunity_id=opp["opportunity_id"],
                    name=opp["name"],
                    score=score,
                    matched_attributes=matched,
                    mismatched_attributes=mismatched,
                    reasons=reasons,
                    source_document=opp.get("source_document", f"{opp['opportunity_id']}.txt"),
                    supporting_evidence=supporting_evidence,
                    score_breakdown=breakdown,
                )
            )

        # Deterministic sort order:
        # 1. Composite score descending
        # 2. Number of mismatches ascending
        # 3. Expected return descending (if numeric)
        # 4. Opportunity ID ascending (tie-breaker)
        ranked_items.sort(
            key=lambda item: (
                item.score,
                -len(item.mismatched_attributes),
                item.supporting_evidence.get("expected_return_max_pct") or 0.0,
                -item.supporting_evidence.get("minimum_investment_inr", 0),
            ),
            reverse=True,
        )

        return ranked_items[:top_k]

    def get_diagnostics(
        self,
        retrieval_result: RetrievalResult,
        top_k: int = 3,
        lexical_scorer=None,
    ) -> List[RankedOpportunity]:
        """
        Extracts diagnostic opportunities for queries that cannot be supported
        (e.g. guarantee requested or unsupported constraints), explicitly labeled
        as NOT satisfying the user query.
        """
        if not retrieval_result.candidate_records:
            return []

        parsed = retrieval_result.parsed_constraints
        diag_items: List[RankedOpportunity] = []

        for idx, opp in enumerate(retrieval_result.candidate_records):
            lex_score = 0.0
            if lexical_scorer:
                q_tokens = parsed.get("free_text_terms", [])
                lex_score = lexical_scorer(q_tokens, opp.get("opportunity_id"))

            score, reasons, matched, mismatched, breakdown = self.score_opportunity(
                opp, parsed, lex_score
            )

            supporting_evidence = {
                "minimum_investment_inr": opp.get("minimum_investment_inr"),
                "tenure_min_months": opp.get("tenure_min_months"),
                "tenure_max_months": opp.get("tenure_max_months"),
                "risk": opp.get("risk"),
                "expected_return_min_pct": opp.get("expected_return_min_pct"),
                "expected_return_max_pct": opp.get("expected_return_max_pct"),
                "return_type": opp.get("return_type"),
                "provider": opp.get("provider"),
                "category": opp.get("category"),
            }

            diag_items.append(
                RankedOpportunity(
                    opportunity_id=opp["opportunity_id"],
                    name=opp["name"],
                    score=score,
                    matched_attributes=matched,
                    mismatched_attributes=mismatched,
                    reasons=reasons,
                    source_document=opp.get("source_document", f"{opp['opportunity_id']}.txt"),
                    supporting_evidence=supporting_evidence,
                    score_breakdown=breakdown,
                    is_diagnostic=True,
                )
            )

        diag_items.sort(
            key=lambda item: (
                item.score,
                -len(item.mismatched_attributes),
                item.supporting_evidence.get("expected_return_max_pct") or 0.0,
            ),
            reverse=True,
        )

        return diag_items[:top_k]
