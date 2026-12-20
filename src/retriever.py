"""
Candidate Retrieval Module.

Performs structured constraint matching and lexical retrieval (TF-IDF)
against normalized opportunity records (outputs/normalized_opportunities.json).
Identifies supported, unsupported, conflicting, and near-match constraints
without fabricating products or returns.
"""

from typing import List, Dict, Any, Optional, Tuple, Set
from dataclasses import dataclass, field, asdict
from pathlib import Path
import json
import math
import re
from collections import Counter

from src.query_parser import parse_financial_query, ParsedQuery

# Ordinal risk scale for distance / near-match computation
RISK_ORDINAL = {
    "Low": 1,
    "Low to Moderate": 2,
    "Moderate": 3,
    "Moderate-High": 4,
    "High": 5,
}


@dataclass
class RetrievalResult:
    """Standardized output structure from the retrieval layer."""

    query: str
    parsed_constraints: Dict[str, Any]
    candidate_opportunity_ids: List[str]
    candidate_records: List[Dict[str, Any]]
    constraint_matches: Dict[str, List[str]]
    constraint_mismatches: Dict[str, List[str]]
    unsupported_constraints: List[str]
    conflict_notes: List[str]
    is_exact_match_found: bool

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class LexicalIndex:
    """
    Standard-library TF-IDF index for transparent lexical retrieval.
    (Note: Lexical matching based on exact token overlap and term frequency;
    not semantic search).
    """

    def __init__(self, corpus: List[Dict[str, Any]]):
        self.corpus = corpus
        self.doc_tokens: List[List[str]] = []
        self.doc_freq: Counter = Counter()
        self.total_docs = len(corpus)
        self._build_index()

    @staticmethod
    def tokenize(text: str) -> List[str]:
        return [t.lower() for t in re.findall(r"\b[a-zA-Z0-9]{2,}\b", text)]

    def _build_index(self):
        for doc in self.corpus:
            text = (
                f"{doc.get('name', '')} {doc.get('provider', '')} "
                f"{doc.get('category', '')} {doc.get('risk', '')} "
                f"{doc.get('return_type', '')}"
            )
            tokens = self.tokenize(text)
            self.doc_tokens.append(tokens)
            unique_tokens = set(tokens)
            for t in unique_tokens:
                self.doc_freq[t] += 1

    def compute_similarity(self, query_tokens: List[str], doc_idx: int) -> float:
        if not query_tokens:
            return 0.0

        d_tokens = self.doc_tokens[doc_idx]
        if not d_tokens:
            return 0.0

        d_counter = Counter(d_tokens)
        doc_len = len(d_tokens)
        score = 0.0

        for q in query_tokens:
            tf = d_counter.get(q, 0) / doc_len
            df = self.doc_freq.get(q, 0)
            idf = math.log(1.0 + (self.total_docs / (1.0 + df)))
            score += tf * idf

        return score


class OpportunityRetriever:
    """
    Hybrid retriever combining structured financial constraints
    and lexical matching.
    """

    def __init__(
        self,
        opportunities_path: str = "outputs/normalized_opportunities.json",
    ):
        self.opportunities_path = Path(opportunities_path)
        self.opportunities: List[Dict[str, Any]] = self._load_opportunities()
        self.lexical_index = LexicalIndex(self.opportunities)

    def _load_opportunities(self) -> List[Dict[str, Any]]:
        if not self.opportunities_path.exists():
            raise FileNotFoundError(
                f"Normalized opportunities file not found at: {self.opportunities_path}. "
                "Please run Phase 2 (run_extraction.py) first."
            )
        with open(self.opportunities_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def retrieve(
        self, query: str, top_k: int = 8
    ) -> RetrievalResult:
        """
        Processes query into candidates, evaluating constraint matches and near-matches.
        """
        parsed: ParsedQuery = parse_financial_query(query)

        unsupported_constraints: List[str] = []
        conflict_notes: List[str] = []

        # 1. Guarantee constraint check
        if parsed.requires_guarantee:
            unsupported_constraints.append(
                "Guaranteed returns: No opportunity in the catalog offers guaranteed returns "
                "(all returns are indicative or market-linked)."
            )

        # 2. Unknown provider constraint check
        if parsed.provider and not parsed.is_provider_known:
            unsupported_constraints.append(
                f"Unrecognized provider: Provider '{parsed.provider}' does not exist in the catalog."
            )
            return RetrievalResult(
                query=query,
                parsed_constraints=parsed.to_dict(),
                candidate_opportunity_ids=[],
                candidate_records=[],
                constraint_matches={},
                constraint_mismatches={},
                unsupported_constraints=unsupported_constraints,
                conflict_notes=[
                    f"No opportunities available because provider '{parsed.provider}' is unrecognized."
                ],
                is_exact_match_found=False,
            )

        # 3. Excessive return expectation check
        if parsed.desired_return_pct and parsed.desired_return_pct > 18.0:
            unsupported_constraints.append(
                f"Requested return of {parsed.desired_return_pct}% exceeds the highest available return in the catalog (18.0% p.a.)."
            )

        # 4. Evaluate all opportunities against query constraints
        query_tokens = (
            parsed.free_text_terms
            + ([parsed.provider.lower()] if parsed.provider else [])
            + ([parsed.category.lower()] if parsed.category else [])
        )

        candidate_evaluations = []

        for idx, opp in enumerate(self.opportunities):
            opp_id = opp["opportunity_id"]
            matches: List[str] = []
            mismatches: List[str] = []
            is_disqualified = False

            # Provider filter (hard filter if explicitly specified)
            if parsed.provider and parsed.is_provider_known:
                if opp["provider"].lower() == parsed.provider.lower():
                    matches.append(f"Provider: matches requested '{opp['provider']}'")
                else:
                    mismatches.append(
                        f"Provider mismatch: '{opp['provider']}' != requested '{parsed.provider}'"
                    )
                    is_disqualified = True

            # Category filter (hard filter if explicitly specified)
            if parsed.category:
                if opp["category"].lower() == parsed.category.lower():
                    matches.append(f"Category: matches requested '{opp['category']}'")
                else:
                    mismatches.append(
                        f"Category mismatch: '{opp['category']}' != requested '{parsed.category}'"
                    )
                    if parsed.provider is None:
                        is_disqualified = True

            # Budget constraint
            if parsed.budget_inr is not None:
                min_inv = opp["minimum_investment_inr"]
                if min_inv <= parsed.budget_inr:
                    matches.append(
                        f"Budget eligible: min investment ₹{min_inv:,} <= budget ₹{parsed.budget_inr:,}"
                    )
                else:
                    diff = min_inv - parsed.budget_inr
                    if min_inv <= parsed.budget_inr * 1.5:
                        mismatches.append(
                            f"Budget near-match: min investment ₹{min_inv:,} exceeds budget by ₹{diff:,} (+{diff/parsed.budget_inr*100:.0f}%)"
                        )
                    else:
                        mismatches.append(
                            f"Budget mismatch: min investment ₹{min_inv:,} exceeds budget ₹{parsed.budget_inr:,}"
                        )
                        # Disqualify only if provider was not explicitly requested
                        if not (
                            parsed.provider
                            and opp["provider"].lower() == parsed.provider.lower()
                        ):
                            is_disqualified = True

            # Tenure constraint (interval overlap)
            if parsed.tenure_min_months is not None:
                o_min = opp["tenure_min_months"] or 0.0
                o_max = opp["tenure_max_months"] or 999.0
                q_min = parsed.tenure_min_months
                q_max = parsed.tenure_max_months or 999.0

                overlap_start = max(o_min, q_min)
                overlap_end = min(o_max, q_max)

                if overlap_start <= overlap_end:
                    matches.append(
                        f"Tenure overlap: holding period {o_min:.0f}-{o_max:.0f}m overlaps requested {q_min:.0f}-{q_max:.0f}m"
                    )
                else:
                    mismatches.append(
                        f"Tenure mismatch: holding period {o_min:.0f}-{o_max:.0f}m outside requested {q_min:.0f}-{q_max:.0f}m"
                    )

            # Risk constraint
            if parsed.risk_preference:
                q_risk = parsed.risk_preference
                o_risk = opp["risk"]
                q_level = RISK_ORDINAL.get(q_risk, 3)
                o_level = RISK_ORDINAL.get(o_risk, 3)
                diff = abs(q_level - o_level)

                if diff == 0:
                    matches.append(f"Risk exact match: '{o_risk}'")
                elif diff == 1:
                    mismatches.append(
                        f"Risk near-match: '{o_risk}' (adjacent to requested '{q_risk}')"
                    )
                else:
                    mismatches.append(
                        f"Risk mismatch: '{o_risk}' (diverges from requested '{q_risk}')"
                    )

            # Return constraint
            if parsed.desired_return_pct is not None:
                target_ret = parsed.desired_return_pct
                if opp["return_type"] == "market-linked":
                    mismatches.append(
                        "Return note: Market-linked variable return, no fixed rate"
                    )
                else:
                    ret_max = opp["expected_return_max_pct"]
                    if ret_max is not None and ret_max >= target_ret:
                        matches.append(
                            f"Return met: expected {ret_max}% >= requested {target_ret}%"
                        )
                    else:
                        mismatches.append(
                            f"Return below target: expected {ret_max}% < requested {target_ret}%"
                        )

            # Guarantee requirement
            if parsed.requires_guarantee:
                mismatches.append(
                    "Guarantee mismatch: Returns are indicative or market-linked, not guaranteed"
                )

            # Lexical score
            lex_score = self.lexical_index.compute_similarity(query_tokens, idx)

            if not is_disqualified:
                total_criteria = len(matches) + len(mismatches)
                match_ratio = len(matches) / max(1, total_criteria)
                is_exact = len(mismatches) == 0

                candidate_evaluations.append(
                    {
                        "opp": opp,
                        "matches": matches,
                        "mismatches": mismatches,
                        "is_exact": is_exact,
                        "match_ratio": match_ratio,
                        "lexical_score": lex_score,
                    }
                )

        # Sort candidate evaluations:
        # Prioritize exact matches, then highest match ratio, then lexical relevance
        candidate_evaluations.sort(
            key=lambda x: (
                x["is_exact"],
                x["match_ratio"],
                x["lexical_score"],
            ),
            reverse=True,
        )

        # Check for specific provider ticket conflicts
        if parsed.provider and parsed.is_provider_known and parsed.budget_inr:
            prov_cands = [
                c
                for c in candidate_evaluations
                if c["opp"]["provider"].lower() == parsed.provider.lower()
            ]
            for c in prov_cands:
                ticket = c["opp"]["minimum_investment_inr"]
                if ticket != parsed.budget_inr:
                    conflict_notes.append(
                        f"Ticket size disparity: Query specified ₹{parsed.budget_inr:,}, "
                        f"but {parsed.provider}'s product '{c['opp']['name']}' requires ₹{ticket:,} minimum investment."
                    )

        top_candidates = candidate_evaluations[:top_k]
        candidate_ids = [c["opp"]["opportunity_id"] for c in top_candidates]
        candidate_recs = [c["opp"] for c in top_candidates]
        c_matches = {c["opp"]["opportunity_id"]: c["matches"] for c in top_candidates}
        c_mismatches = {
            c["opp"]["opportunity_id"]: c["mismatches"] for c in top_candidates
        }
        has_exact = any(c["is_exact"] for c in top_candidates)

        return RetrievalResult(
            query=query,
            parsed_constraints=parsed.to_dict(),
            candidate_opportunity_ids=candidate_ids,
            candidate_records=candidate_recs,
            constraint_matches=c_matches,
            constraint_mismatches=c_mismatches,
            unsupported_constraints=unsupported_constraints,
            conflict_notes=conflict_notes,
            is_exact_match_found=has_exact,
        )
