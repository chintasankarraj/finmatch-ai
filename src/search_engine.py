"""
Upgraded Dynamic Search & Recommendation Engine.

Builds on top of the core query parser, retriever, and ranker to add:
  1. Dynamic catalog vocabulary (providers & categories loaded live from DB)
  2. Full-text BM25 lexical scoring alongside classic TF-IDF
  3. Editable constraint overrides (for interactive UI chips)
  4. Configurable multi-factor weights & budget-stretch policies
  5. Strict separation of supported recommendations vs diagnostic context
  6. Side-by-side comparison and investor risk profiling helpers
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from src.database import FinMatchDB
from src.query_parser import (
    KNOWN_CATEGORIES,
    KNOWN_PROVIDERS,
    ParsedQuery,
    parse_financial_query,
)
from src.ranker import DEFAULT_WEIGHTS, OpportunityRanker, RankedOpportunity
from src.retriever import LexicalIndex, RISK_ORDINAL, RetrievalResult


BOILERPLATE_TOKENS = {
    "minimum",
    "investment",
    "tenure",
    "months",
    "month",
    "years",
    "year",
    "return",
    "returns",
    "information",
    "published",
    "stated",
    "reference",
    "guaranteed",
    "guarantee",
    "classification",
    "intended",
    "holding",
    "period",
    "suggested",
    "duration",
    "maturity",
    "entry",
    "ticket",
    "size",
    "starts",
    "investors",
    "may",
    "participate",
    "from",
    "classified",
    "opportunity",
    "provider",
    "category",
    "this",
    "the",
    "are",
    "not",
    "is",
    "at",
    "to",
}


# Lightweight financial concept dictionary for semantic query expansion
# (enables fuzzy natural-language matching offline with zero ML-runtime bloat)
SEMANTIC_CONCEPTS: Dict[str, List[str]] = {
    "emergency": ["liquid", "overnight", "treasury", "sgov", "cash", "short", "gilt", "low"],
    "cash": ["liquid", "treasury", "sgov", "overnight", "money", "low"],
    "safe": ["liquid", "gilt", "treasury", "bond", "conservative", "low", "sgov", "bnd"],
    "parking": ["liquid", "treasury", "sgov", "overnight", "short"],
    "gold": ["gold", "goldbees", "gld", "commodity", "bullion", "hedge"],
    "inflation": ["gold", "goldbees", "gld", "equity", "flexi", "index", "nifty"],
    "hedge": ["gold", "goldbees", "gld", "bond", "gilt", "treasury"],
    "tax": ["elss", "80c", "saver", "axis", "dsp"],
    "80c": ["elss", "tax", "saver"],
    "ai": ["nvda", "nvidia", "msft", "microsoft", "googl", "alphabet", "qqq", "itbees", "tech", "nasdaq"],
    "semiconductor": ["nvda", "nvidia", "qqq", "tech", "itbees"],
    "chip": ["nvda", "nvidia", "qqq", "tech"],
    "hardware": ["nvda", "aapl", "apple", "qqq", "tech"],
    "tech": ["qqq", "itbees", "nvda", "aapl", "msft", "googl", "nasdaq", "technology"],
    "us": ["spy", "qqq", "vti", "bnd", "sgov", "gld", "aapl", "msft", "googl", "nvda", "global"],
    "america": ["spy", "qqq", "vti", "bnd", "sgov", "aapl", "msft", "googl", "nvda"],
    "global": ["spy", "qqq", "vti", "bnd", "sgov", "gld", "us", "nasdaq", "spdr", "vanguard"],
    "passive": ["index", "nifty", "niftybees", "spy", "vti", "etf"],
    "growth": ["flexi", "mid", "small", "qqq", "nvda", "equity", "large"],
    "wealth": ["flexi", "nifty", "index", "spy", "vti", "equity", "large", "mid"],
    "retirement": ["flexi", "index", "nifty", "hybrid", "vti", "spy", "large"],
    "fd": ["deposit", "liquid", "gilt", "bond", "treasury", "fixed"],
    "dividend": ["bond", "gilt", "treasury", "conservative", "hybrid", "bnd"],
}


def expand_semantic_tokens(tokens: List[str]) -> List[str]:
    """Expands query tokens using financial domain concepts for semantic recall."""
    expanded = list(tokens)
    seen = {t.lower() for t in tokens}
    for t in tokens:
        tl = t.lower()
        for syn in SEMANTIC_CONCEPTS.get(tl, []):
            if syn not in seen:
                expanded.append(syn)
                seen.add(syn)
    return expanded


class BM25Index:
    """
    Pure Python field-weighted BM25F index over opportunity metadata and raw text.
    High-signal structured fields (name, provider, category, risk) are boosted while
    repetitive document boilerplate tokens are filtered out.
    """

    FIELD_WEIGHTS = {
        "name": 3.0,
        "provider": 2.5,
        "category": 2.5,
        "risk": 1.5,
        "return_type": 1.0,
        "raw_text": 0.4,
    }

    def __init__(
        self,
        corpus: List[Dict[str, Any]],
        k1: float = 1.5,
        b: float = 0.75,
        include_raw_text: bool = True,
    ):
        self.corpus = corpus
        self.k1 = k1
        self.b = b
        self.include_raw_text = include_raw_text
        self.doc_tokens: List[List[str]] = []
        self.doc_counters: List[Dict[str, float]] = []
        self.doc_lens: List[float] = []
        self.doc_freq: Counter = Counter()
        self.total_docs = len(corpus)
        self.avg_dl = 0.0
        self.id_to_idx: Dict[str, int] = {}
        self._build()

    @staticmethod
    def tokenize(text: str, drop_boilerplate: bool = False) -> List[str]:
        toks = [t.lower() for t in re.findall(r"\b[a-zA-Z0-9]{2,}\b", text)]
        if drop_boilerplate:
            toks = [t for t in toks if t not in BOILERPLATE_TOKENS]
        return toks

    def _build(self) -> None:
        total_len = 0.0
        for idx, doc in enumerate(self.corpus):
            self.id_to_idx[doc["opportunity_id"]] = idx
            weighted_tf: Dict[str, float] = {}
            all_tokens: List[str] = []
            weighted_len = 0.0

            for field_name, f_weight in self.FIELD_WEIGHTS.items():
                if field_name == "raw_text" and not self.include_raw_text:
                    continue
                raw_val = str(doc.get(field_name, "") or "")
                toks = self.tokenize(raw_val, drop_boilerplate=(field_name == "raw_text"))
                all_tokens.extend(toks)
                weighted_len += len(toks) * f_weight
                for t in toks:
                    weighted_tf[t] = weighted_tf.get(t, 0.0) + f_weight

            self.doc_tokens.append(all_tokens)
            self.doc_counters.append(weighted_tf)
            self.doc_lens.append(weighted_len)
            total_len += weighted_len
            for t in weighted_tf:
                self.doc_freq[t] += 1

        self.avg_dl = (total_len / self.total_docs) if self.total_docs else 1.0

    def compute_similarity(self, query_tokens: List[str], doc_idx: int) -> float:
        if not query_tokens or doc_idx < 0 or doc_idx >= self.total_docs:
            return 0.0
        dl = self.doc_lens[doc_idx]
        if dl <= 0.0:
            return 0.0
        counter = self.doc_counters[doc_idx]
        score = 0.0
        for q in set(query_tokens):
            q_low = q.lower()
            tf = counter.get(q_low, 0.0)
            if tf <= 0.0:
                continue
            df = self.doc_freq.get(q_low, 0)
            idf = math.log(1.0 + (self.total_docs - df + 0.5) / (df + 0.5))
            denom = tf + self.k1 * (1.0 - self.b + self.b * (dl / self.avg_dl))
            score += idf * (tf * (self.k1 + 1.0)) / denom
        # Squash smoothly to [0, 1] so ranker weighting remains calibrated
        return 1.0 - math.exp(-0.45 * score) if score > 0 else 0.0

    def score_by_id(self, query_tokens: List[str], opp_id: str) -> float:
        idx = self.id_to_idx.get(opp_id, -1)
        return self.compute_similarity(query_tokens, idx)


def parse_query_dynamic(
    query_text: str,
    known_providers: List[str],
    known_categories: List[str],
) -> ParsedQuery:
    """
    Runs the core financial query parser, then re-checks dynamic catalog
    providers and categories added via live ingestion.
    """
    parsed = parse_financial_query(query_text)

    # Check dynamic providers FIRST (longer names first to avoid substring collisions)
    sorted_providers = sorted(set(known_providers) | set(KNOWN_PROVIDERS), key=len, reverse=True)
    matched_known_first = next(
        (p for p in sorted_providers if p in known_providers and re.search(rf"\b{re.escape(p)}\b", query_text, re.IGNORECASE)),
        None,
    )
    if matched_known_first and (not parsed.provider or not parsed.is_provider_known):
        parsed.provider = matched_known_first
        parsed.is_provider_known = True
    elif parsed.provider and not parsed.is_provider_known:
        matched = next(
            (p for p in sorted_providers if p.lower() == parsed.provider.lower()),
            None,
        )
        if matched:
            parsed.provider = matched
            parsed.is_provider_known = True
    elif not parsed.provider:
        for p in sorted_providers:
            if re.search(rf"\b{re.escape(p)}\b", query_text, re.IGNORECASE):
                parsed.provider = p
                parsed.is_provider_known = True
                break

    # Check dynamic categories (prefer specific categories over generic "Mutual Fund")
    sorted_cats = sorted(set(known_categories) | set(KNOWN_CATEGORIES), key=len, reverse=True)
    for c in sorted_cats:
        if c.lower() == "mutual fund":
            continue
        if re.search(rf"\b{re.escape(c)}\b", query_text, re.IGNORECASE):
            parsed.category = c
            break
    if parsed.category and parsed.category.lower() == "mutual fund":
        parsed.category = None
    # Common Indian MF shorthand category mapping
    if not parsed.category:
        ql = query_text.lower()
        for phrase, cat_match in (
            ("small cap", "Small Cap Equity"),
            ("mid cap", "Mid Cap Equity"),
            ("large cap", "Large Cap Equity"),
            ("flexi cap", "Flexi Cap Equity"),
            ("multi cap", "Multi Cap Equity"),
            ("balanced advantage", "Balanced Advantage"),
            ("elss", "ELSS Tax Saver"),
            ("tax saver", "ELSS Tax Saver"),
            ("contra", "Contra Equity"),
            ("nifty 50", "Index Fund"),
            ("index fund", "Index Fund"),
            ("gold etf", "Gold ETF"),
            ("liquid fund", "Liquid Fund"),
            ("gilt fund", "Gilt Fund"),
        ):
            if phrase in ql and any(kc.lower() == cat_match.lower() for kc in known_categories):
                parsed.category = cat_match
                break

    return parsed


class FinMatchSearchEngine:
    """
    Production-ready wrapper powering the FinMatch AI API & Dashboard.
    Supports hot-reloading whenever new documents are ingested into SQLite.
    """

    def __init__(self, db: FinMatchDB):
        self.db = db
        self._lock = threading.RLock()
        self.opportunities: List[Dict[str, Any]] = []
        self.known_providers: List[str] = []
        self.known_categories: List[str] = []
        self.tfidf_index: Optional[LexicalIndex] = None
        self.bm25_index: Optional[BM25Index] = None
        self.max_catalog_return_pct: float = 18.0
        self.reload()

    def reload(self) -> None:
        opps = self.db.list_opportunities(include_meta=True)
        providers, categories = self.db.get_catalog_vocabulary()
        tfidf_idx = LexicalIndex(opps)
        bm25_idx = BM25Index(opps, include_raw_text=True)
        returns = [
            float(o["expected_return_max_pct"])
            for o in opps
            if o.get("expected_return_max_pct") is not None
        ]
        max_ret = max(returns) if returns else 18.0
        with self._lock:
            self.opportunities = opps
            self.known_providers = providers
            self.known_categories = categories
            self.tfidf_index = tfidf_idx
            self.bm25_index = bm25_idx
            self.max_catalog_return_pct = max_ret

    def _lexical_score(
        self, query_tokens: List[str], opp_id: str, mode: str
    ) -> float:
        idx = next(
            (i for i, o in enumerate(self.opportunities) if o["opportunity_id"] == opp_id),
            -1,
        )
        if idx < 0:
            return 0.0
        tfidf_s = self.tfidf_index.compute_similarity(query_tokens, idx) if self.tfidf_index else 0.0
        bm25_s = self.bm25_index.compute_similarity(query_tokens, idx) if self.bm25_index else 0.0
        if mode == "tfidf":
            return tfidf_s
        if mode == "bm25":
            return bm25_s
        # Semantic concept-expanded BM25F blend (Reciprocal-inspired hybrid)
        sem_tokens = expand_semantic_tokens(query_tokens)
        sem_s = self.bm25_index.compute_similarity(sem_tokens, idx) if self.bm25_index else 0.0
        return 0.45 * sem_s + 0.30 * bm25_s + 0.25 * tfidf_s

    def _apply_overrides(
        self, parsed: ParsedQuery, overrides: Optional[Dict[str, Any]]
    ) -> ParsedQuery:
        if not overrides:
            return parsed
        if "budget_inr" in overrides:
            val = overrides["budget_inr"]
            parsed.budget_inr = int(val) if val not in (None, "") else None
        if "risk_preference" in overrides:
            val = overrides["risk_preference"]
            parsed.risk_preference = str(val) if val not in (None, "") else None
        if "tenure_min_months" in overrides:
            val = overrides["tenure_min_months"]
            parsed.tenure_min_months = float(val) if val not in (None, "") else None
        if "tenure_max_months" in overrides:
            val = overrides["tenure_max_months"]
            parsed.tenure_max_months = float(val) if val not in (None, "") else None
        if "desired_return_pct" in overrides:
            val = overrides["desired_return_pct"]
            parsed.desired_return_pct = float(val) if val not in (None, "") else None
        if "requires_guarantee" in overrides:
            parsed.requires_guarantee = bool(overrides["requires_guarantee"])
        if "provider" in overrides:
            val = overrides["provider"]
            if val in (None, ""):
                parsed.provider = None
                parsed.is_provider_known = True
            else:
                parsed.provider = str(val)
                parsed.is_provider_known = any(
                    p.lower() == str(val).lower() for p in self.known_providers
                )
        if "category" in overrides:
            val = overrides["category"]
            parsed.category = str(val) if val not in (None, "") else None
        return parsed

    def search(
        self,
        query: str,
        top_k: int = 5,
        mode: str = "hybrid",
        weights: Optional[Dict[str, float]] = None,
        overrides: Optional[Dict[str, Any]] = None,
        budget_stretch_factor: float = 1.5,
        market: Optional[str] = None,
        log_to_db: bool = True,
    ) -> Dict[str, Any]:
        with self._lock:
            return self._search_locked(
                query=query,
                top_k=top_k,
                mode=mode,
                weights=weights,
                overrides=overrides,
                budget_stretch_factor=budget_stretch_factor,
                market=market,
                log_to_db=log_to_db,
            )

    def _search_locked(
        self,
        query: str,
        top_k: int = 5,
        mode: str = "hybrid",
        weights: Optional[Dict[str, float]] = None,
        overrides: Optional[Dict[str, Any]] = None,
        budget_stretch_factor: float = 1.5,
        market: Optional[str] = None,
        log_to_db: bool = True,
    ) -> Dict[str, Any]:
        """
        Full pipeline: dynamic parse -> override -> structured retrieval ->
        guardrail check -> multi-factor explainable ranking -> audit log.
        """
        t0 = time.perf_counter()
        mode = mode if mode in {"hybrid", "tfidf", "bm25"} else "hybrid"

        parsed = parse_query_dynamic(query, self.known_providers, self.known_categories)
        parsed = self._apply_overrides(parsed, overrides)

        unsupported_constraints: List[str] = []
        conflict_notes: List[str] = []

        if parsed.requires_guarantee:
            unsupported_constraints.append(
                "Guaranteed returns: No opportunity in the catalog offers guaranteed returns "
                "(all returns are indicative or market-linked)."
            )

        if parsed.provider and not parsed.is_provider_known:
            unsupported_constraints.append(
                f"Unrecognized provider: Provider '{parsed.provider}' does not exist in the catalog."
            )
            conflict_notes.append(
                f"No opportunities available because provider '{parsed.provider}' is unrecognized."
            )
            latency_ms = (time.perf_counter() - t0) * 1000.0
            if log_to_db:
                self.db.log_query(query, mode, parsed.to_dict(), [], True, latency_ms)
            return {
                "query": query,
                "mode": mode,
                "parsed_constraints": parsed.to_dict(),
                "weights_used": (weights or DEFAULT_WEIGHTS).copy(),
                "results": [],
                "diagnostics": [],
                "unsupported_constraints": unsupported_constraints,
                "conflict_notes": conflict_notes,
                "is_exact_match_found": False,
                "guardrail_triggered": True,
                "candidate_pool_size": 0,
                "latency_ms": round(latency_ms, 2),
                "disclaimer": (
                    "All displayed returns are indicative, range-based, or market-linked — "
                    "never guaranteed. This tool provides informational decision support, not financial advice."
                ),
            }

        if (
            parsed.desired_return_pct is not None
            and parsed.desired_return_pct > self.max_catalog_return_pct
        ):
            unsupported_constraints.append(
                f"Requested return of {parsed.desired_return_pct}% exceeds the highest available "
                f"return in the catalog ({self.max_catalog_return_pct}% p.a.)."
            )

        query_tokens = (
            list(parsed.free_text_terms)
            + ([parsed.provider.lower()] if parsed.provider else [])
            + ([parsed.category.lower()] if parsed.category else [])
        )

        is_vs_query = bool(re.search(r"\b(?:vs\.?|versus|compare)\b", query, re.IGNORECASE))
        evals: List[Dict[str, Any]] = []
        for opp in self.opportunities:
            if market and market != "all" and opp.get("market") != market:
                continue
            matches: List[str] = []
            mismatches: List[str] = []
            disqualified = False

            if parsed.provider and parsed.is_provider_known:
                if opp["provider"].lower() == parsed.provider.lower():
                    matches.append(f"Provider: matches requested '{opp['provider']}'")
                else:
                    mismatches.append(f"Provider mismatch: '{opp['provider']}'")
                    if not is_vs_query:
                        disqualified = True

            if parsed.category:
                if opp["category"].lower() == parsed.category.lower():
                    matches.append(f"Category: matches requested '{opp['category']}'")
                else:
                    mismatches.append(f"Category mismatch: '{opp['category']}'")
                    if parsed.provider is None and not is_vs_query:
                        disqualified = True

            if parsed.budget_inr is not None:
                min_inv = opp["minimum_investment_inr"]
                if min_inv <= parsed.budget_inr:
                    matches.append(f"Budget eligible: ₹{min_inv:,.0f} <= ₹{parsed.budget_inr:,.0f}")
                elif min_inv <= parsed.budget_inr * budget_stretch_factor:
                    diff = min_inv - parsed.budget_inr
                    mismatches.append(
                        f"Budget near-match: ₹{min_inv:,.0f} (+{diff/parsed.budget_inr*100:.0f}%)"
                    )
                else:
                    mismatches.append(f"Budget mismatch: ₹{min_inv:,.0f} > ₹{parsed.budget_inr:,.0f}")
                    if not (
                        parsed.provider
                        and opp["provider"].lower() == parsed.provider.lower()
                    ):
                        disqualified = True

            if parsed.tenure_min_months is not None:
                o_min = opp["tenure_min_months"] or 0.0
                o_max = opp["tenure_max_months"] or 999.0
                q_min = parsed.tenure_min_months
                q_max = parsed.tenure_max_months or 999.0
                if max(o_min, q_min) <= min(o_max, q_max):
                    matches.append(f"Tenure overlap: {o_min:.0f}-{o_max:.0f}m")
                else:
                    mismatches.append(f"Tenure mismatch: {o_min:.0f}-{o_max:.0f}m")

            if parsed.risk_preference:
                q_lvl = RISK_ORDINAL.get(parsed.risk_preference, 3)
                o_lvl = RISK_ORDINAL.get(opp["risk"], 3)
                diff = abs(q_lvl - o_lvl)
                if diff == 0:
                    matches.append(f"Risk exact match: '{opp['risk']}'")
                elif diff == 1:
                    mismatches.append(f"Risk near-match: '{opp['risk']}'")
                else:
                    mismatches.append(f"Risk mismatch: '{opp['risk']}'")

            if parsed.desired_return_pct is not None:
                cagr_ref = opp.get("cagr_1y_pct")
                r_max = opp.get("expected_return_max_pct")
                if cagr_ref is not None:
                    if float(cagr_ref) >= parsed.desired_return_pct:
                        matches.append(f"Trailing 1Y CAGR: {cagr_ref}% >= {parsed.desired_return_pct}%")
                    else:
                        mismatches.append(f"Trailing 1Y CAGR: {cagr_ref}% < {parsed.desired_return_pct}%")
                elif opp["return_type"] == "market-linked":
                    mismatches.append("Market-linked variable return")
                else:
                    if r_max is not None and r_max >= parsed.desired_return_pct:
                        matches.append(f"Return met: {r_max}% >= {parsed.desired_return_pct}%")
                    else:
                        mismatches.append(f"Return below target: {r_max}% < {parsed.desired_return_pct}%")

            if parsed.requires_guarantee:
                mismatches.append("Guarantee mismatch: Returns are not guaranteed")

            lex_s = self._lexical_score(query_tokens, opp["opportunity_id"], mode)
            if not disqualified:
                total_c = len(matches) + len(mismatches)
                evals.append(
                    {
                        "opp": opp,
                        "matches": matches,
                        "mismatches": mismatches,
                        "is_exact": len(mismatches) == 0,
                        "match_ratio": len(matches) / max(1, total_c),
                        "lexical_score": lex_s,
                    }
                )

        evals.sort(
            key=lambda x: (x["is_exact"], x["match_ratio"], x["lexical_score"]),
            reverse=True,
        )

        # Provider ticket conflict notes
        if parsed.provider and parsed.is_provider_known and parsed.budget_inr:
            for c in evals:
                if c["opp"]["provider"].lower() == parsed.provider.lower():
                    ticket = c["opp"]["minimum_investment_inr"]
                    if ticket != parsed.budget_inr:
                        conflict_notes.append(
                            f"Ticket size disparity: Query specified ₹{parsed.budget_inr:,}, "
                            f"but {parsed.provider}'s product '{c['opp']['name']}' requires ₹{ticket:,.0f} minimum investment."
                        )

        pool_k = max(top_k, 10)
        top_cands = evals[:pool_k]
        retrieval_result = RetrievalResult(
            query=query,
            parsed_constraints=parsed.to_dict(),
            candidate_opportunity_ids=[c["opp"]["opportunity_id"] for c in top_cands],
            candidate_records=[c["opp"] for c in top_cands],
            constraint_matches={c["opp"]["opportunity_id"]: c["matches"] for c in top_cands},
            constraint_mismatches={c["opp"]["opportunity_id"]: c["mismatches"] for c in top_cands},
            unsupported_constraints=unsupported_constraints,
            conflict_notes=conflict_notes,
            is_exact_match_found=any(c["is_exact"] for c in top_cands),
        )

        ranker = OpportunityRanker(weights=weights)
        lex_fn = lambda tokens, opp_id: self._lexical_score(tokens, opp_id, mode)

        ranked_items: List[RankedOpportunity] = ranker.rank(
            retrieval_result, top_k=top_k, lexical_scorer=lex_fn
        )
        diagnostics: List[RankedOpportunity] = []
        guardrail_triggered = bool(unsupported_constraints)

        if parsed.requires_guarantee:
            diagnostics = ranker.get_diagnostics(
                retrieval_result, top_k=3, lexical_scorer=lex_fn
            )

        # Attach full source text snippet & metadata flags cleanly
        opp_lookup = {o["opportunity_id"]: o for o in self.opportunities}

        def _enrich(item: RankedOpportunity) -> Dict[str, Any]:
            d = item.to_dict()
            src = opp_lookup.get(item.opportunity_id, {})
            d["raw_text"] = src.get("raw_text", "")
            d["source_format"] = src.get("source_format", "live")
            d["extraction_confidence"] = src.get("extraction_confidence", 1.0)
            d["is_core"] = src.get("is_core", False)
            d["market"] = src.get("market", "uploaded")
            d["currency"] = src.get("currency", "INR")
            d["latest_price"] = src.get("latest_price")
            d["latest_price_inr"] = src.get("latest_price_inr")
            d["price_date"] = src.get("price_date")
            d["cagr_1y_pct"] = src.get("cagr_1y_pct")
            d["cagr_3y_pct"] = src.get("cagr_3y_pct")
            d["cagr_5y_pct"] = src.get("cagr_5y_pct")
            d["volatility_pct"] = src.get("volatility_pct")
            d["max_drawdown_pct"] = src.get("max_drawdown_pct")
            d["sparkline"] = src.get("sparkline", [])
            d["sparkline_3y"] = src.get("sparkline_3y", [])
            d["sparkline_5y"] = src.get("sparkline_5y", [])
            d["external_symbol"] = src.get("external_symbol")
            d["data_source"] = src.get("data_source", "manual")
            d["last_synced_at"] = src.get("last_synced_at")
            return d

        enriched_results = [_enrich(r) for r in ranked_items]
        enriched_diagnostics = [_enrich(r) for r in diagnostics]

        latency_ms = (time.perf_counter() - t0) * 1000.0
        if log_to_db:
            self.db.log_query(
                query_text=query,
                mode=mode,
                parsed_constraints=parsed.to_dict(),
                top_ids=[r.opportunity_id for r in ranked_items],
                guardrail_triggered=guardrail_triggered,
                latency_ms=latency_ms,
            )

        return {
            "query": query,
            "mode": mode,
            "parsed_constraints": parsed.to_dict(),
            "weights_used": {k: round(v, 4) for k, v in ranker.weights.items()},
            "results": enriched_results,
            "diagnostics": enriched_diagnostics,
            "unsupported_constraints": unsupported_constraints,
            "conflict_notes": conflict_notes,
            "is_exact_match_found": retrieval_result.is_exact_match_found,
            "guardrail_triggered": guardrail_triggered,
            "candidate_pool_size": len(evals),
            "latency_ms": round(latency_ms, 2),
            "disclaimer": (
                "Live prices/NAVs are sourced from AMFI India (api.mfapi.in) and Yahoo Finance. "
                "Trailing 1Y/3Y CAGRs reflect past historical performance — NEVER guaranteed future returns. "
                "For informational screening only, not SEBI/SEC-registered investment advice."
            ),
        }

    def compare(self, opportunity_ids: List[str]) -> Dict[str, Any]:
        """Builds a side-by-side comparison matrix with relative best-in-class flags."""
        items = []
        for oid in opportunity_ids:
            rec = self.db.get_opportunity(oid, include_meta=True)
            if rec:
                items.append(rec)

        if not items:
            return {"opportunities": [], "highlights": {}}

        numeric_returns = [
            (o["opportunity_id"], float(o["expected_return_max_pct"]))
            for o in items
            if o.get("expected_return_max_pct") is not None
        ]
        lowest_ticket = min(items, key=lambda o: float(o["minimum_investment_inr"]))
        lowest_risk = min(items, key=lambda o: RISK_ORDINAL.get(o["risk"], 3))
        shortest_tenure = min(
            items,
            key=lambda o: float(o["tenure_min_months"]) if o.get("tenure_min_months") is not None else 999.0,
        )
        highest_return_id = max(numeric_returns, key=lambda x: x[1])[0] if numeric_returns else None

        return {
            "opportunities": items,
            "highlights": {
                "lowest_ticket_id": lowest_ticket["opportunity_id"],
                "lowest_risk_id": lowest_risk["opportunity_id"],
                "shortest_tenure_id": shortest_tenure["opportunity_id"],
                "highest_return_id": highest_return_id,
            },
        }


def compute_risk_profile(answers: Dict[str, int]) -> Dict[str, Any]:
    """
    Deterministic 5-question investor suitability profiler.
    Each answer is scored 1 (most conservative) to 5 (most aggressive).
    """
    weights = {
        "horizon": 0.25,
        "loss_tolerance": 0.30,
        "experience": 0.15,
        "income_stability": 0.15,
        "return_goal": 0.15,
    }
    weighted_sum = 0.0
    total_w = 0.0
    for key, w in weights.items():
        val = int(answers.get(key, 3))
        val = max(1, min(5, val))
        weighted_sum += val * w
        total_w += w

    score = round((weighted_sum / total_w) if total_w else 3.0, 2)
    if score < 1.8:
        risk_label = "Low"
        persona = "Capital Preserver"
        horizon_text = "6 to 12 months"
        desc = "Prioritizes liquidity and capital preservation with minimal volatility."
    elif score < 2.6:
        risk_label = "Low to Moderate"
        persona = "Cautious Income Seeker"
        horizon_text = "12 to 18 months"
        desc = "Seeks modest income above savings rates while limiting downside swings."
    elif score < 3.4:
        risk_label = "Moderate"
        persona = "Balanced Builder"
        horizon_text = "around 2 years"
        desc = "Balances predictable income with selective growth opportunities."
    elif score < 4.2:
        risk_label = "Moderate-High"
        persona = "Growth-Oriented Investor"
        horizon_text = "2 to 3 years"
        desc = "Comfortable accepting interim fluctuations for stronger indicative yields."
    else:
        risk_label = "High"
        persona = "High-Conviction Growth"
        horizon_text = "3 to 5 years"
        desc = "Accepts significant volatility and longer lock-ins in pursuit of higher returns."

    budget = int(answers.get("budget_inr", 200000))
    suggested_query = (
        f"I have ₹{budget:,}, prefer {risk_label.lower()} risk, and can invest for {horizon_text}."
    )

    return {
        "score": score,
        "max_score": 5.0,
        "risk_preference": risk_label,
        "persona": persona,
        "description": desc,
        "suggested_horizon": horizon_text,
        "suggested_budget_inr": budget,
        "suggested_query": suggested_query,
    }
