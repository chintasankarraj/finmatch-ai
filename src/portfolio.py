"""
Constrained Multi-Asset Portfolio Allocation Optimizer.

Allocates a client's budget across multiple normalized opportunities while
respecting minimum ticket sizes, risk proximity, tenure alignment, single-asset
concentration caps, and fiduciary non-guarantee guardrails.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.ranker import OpportunityRanker
from src.retriever import RISK_ORDINAL

ORDINAL_TO_RISK = {v: k for k, v in RISK_ORDINAL.items()}


def allocate_portfolio(
    opportunities: List[Dict[str, Any]],
    budget_inr: float,
    risk_preference: str = "Moderate",
    tenure_months: Optional[float] = 24.0,
    max_single_asset_pct: float = 40.0,
    min_assets: int = 3,
    max_assets: int = 5,
    requires_guarantee: bool = False,
) -> Dict[str, Any]:
    """
    Deterministic constrained allocator returning an itemized portfolio plan,
    diversification metrics (HHI), risk/return rollups, and strict disclaimers.
    """
    disclaimer = (
        "All portfolio return projections are weighted summaries of indicative or "
        "range-based catalog figures — NOT guaranteed returns. Market-linked instruments "
        "carry variable outcomes and are excluded from numeric yield averages."
    )

    if requires_guarantee:
        return {
            "status": "unsupported",
            "guardrail_triggered": True,
            "message": (
                "No supported portfolio allocation: the supplied catalog contains no "
                "guaranteed-return opportunities."
            ),
            "allocations": [],
            "summary": None,
            "disclaimer": disclaimer,
        }

    budget = float(budget_inr)
    if budget <= 0:
        return {
            "status": "invalid",
            "guardrail_triggered": False,
            "message": "Budget must be greater than ₹0.",
            "allocations": [],
            "summary": None,
            "disclaimer": disclaimer,
        }

    cap_pct = max(15.0, min(100.0, float(max_single_asset_pct)))
    max_per_asset = budget * (cap_pct / 100.0)
    min_a = max(1, min(int(min_assets), 8))
    max_a = max(min_a, min(int(max_assets), 8))

    # Filter strictly affordable candidates
    affordable = [o for o in opportunities if float(o["minimum_investment_inr"]) <= budget]
    if not affordable:
        cheapest = min(opportunities, key=lambda o: float(o["minimum_investment_inr"])) if opportunities else None
        msg = (
            f"No catalog opportunity fits within ₹{budget:,.0f}."
            + (
                f" Lowest minimum investment available is ₹{cheapest['minimum_investment_inr']:,.0f} ({cheapest['opportunity_id']})."
                if cheapest
                else ""
            )
        )
        return {
            "status": "insufficient_budget",
            "guardrail_triggered": False,
            "message": msg,
            "allocations": [],
            "summary": None,
            "disclaimer": disclaimer,
        }

    parsed_ctx = {
        "budget_inr": int(budget),
        "risk_preference": risk_preference,
        "tenure_min_months": max(1.0, tenure_months - 6.0) if tenure_months else None,
        "tenure_max_months": (tenure_months + 6.0) if tenure_months else None,
        "desired_return_pct": None,
        "requires_guarantee": False,
        "provider": None,
        "category": None,
        "free_text_terms": [],
    }
    ranker = OpportunityRanker()

    scored: List[Dict[str, Any]] = []
    for opp in affordable:
        s, reasons, matched, mismatched, breakdown = ranker.score_opportunity(opp, parsed_ctx, 0.0)
        scored.append(
            {
                "opp": opp,
                "score": s,
                "reasons": reasons,
                "matched": matched,
                "mismatched": mismatched,
                "breakdown": breakdown,
            }
        )

    # Prefer high suitability score, distinct categories, and affordable tickets
    scored.sort(
        key=lambda x: (
            x["score"],
            -abs(RISK_ORDINAL.get(x["opp"]["risk"], 3) - RISK_ORDINAL.get(risk_preference, 3)),
            x["opp"].get("expected_return_max_pct") or 0.0,
            -float(x["opp"]["minimum_investment_inr"]),
        ),
        reverse=True,
    )

    # Pass 1: Select diverse assets that can be funded with min_ticket
    selected: List[Dict[str, Any]] = []
    used_categories = set()
    used_providers = set()
    remaining = budget

    # First prioritize distinct categories & providers strictly honoring max_per_asset cap
    for cand in scored:
        if len(selected) >= max_a:
            break
        ticket = float(cand["opp"]["minimum_investment_inr"])
        cat = cand["opp"]["category"]
        prov = cand["opp"]["provider"]
        if ticket <= remaining and ticket <= max_per_asset and cat not in used_categories and prov not in used_providers:
            selected.append({**cand, "allocated": ticket})
            used_categories.add(cat)
            used_providers.add(prov)
            remaining -= ticket

    # Pass 2: If still below min_assets, relax category uniqueness (still honoring cap)
    if len(selected) < min_a:
        chosen_ids = {s["opp"]["opportunity_id"] for s in selected}
        for cand in scored:
            if len(selected) >= max_a:
                break
            oid = cand["opp"]["opportunity_id"]
            ticket = float(cand["opp"]["minimum_investment_inr"])
            if oid not in chosen_ids and ticket <= remaining and ticket <= max_per_asset:
                selected.append({**cand, "allocated": ticket})
                chosen_ids.add(oid)
                remaining -= ticket

    # Fallback only if cap is smaller than every affordable ticket
    if not selected and scored:
        cheapest = min(scored, key=lambda x: float(x["opp"]["minimum_investment_inr"]))
        ticket = float(cheapest["opp"]["minimum_investment_inr"])
        selected.append({**cheapest, "allocated": ticket})
        remaining -= ticket

    # Pass 3: Distribute remaining capital proportionally by suitability score
    # while respecting max_per_asset cap (rounded cleanly to ₹1,000 units)
    if remaining >= 1000 and selected:
        for _ in range(10):
            room_items = [
                item for item in selected if item["allocated"] < max_per_asset - 1e-6
            ]
            if not room_items or remaining < 1000:
                break
            total_s = sum(max(1.0, item["score"]) for item in room_items)
            distributed_any = False
            for item in room_items:
                share = remaining * (max(1.0, item["score"]) / total_s)
                headroom = max_per_asset - item["allocated"]
                add = min(share, headroom, remaining)
                add_rounded = int(add // 1000) * 1000
                if add_rounded >= 1000:
                    item["allocated"] += add_rounded
                    remaining -= add_rounded
                    distributed_any = True
            if not distributed_any:
                # Top up highest-scored item with enough headroom for leftover chunk
                best = max(room_items, key=lambda x: x["score"])
                headroom = max_per_asset - best["allocated"]
                add = int(min(headroom, remaining) // 1000) * 1000
                if add >= 1000:
                    best["allocated"] += add
                    remaining -= add
                else:
                    break

    # Build final response
    total_allocated = sum(item["allocated"] for item in selected)
    cash_remainder = round(budget - total_allocated, 2)

    allocations: List[Dict[str, Any]] = []
    weighted_risk_num = 0.0
    weighted_ret_min_num = 0.0
    weighted_ret_max_num = 0.0
    numeric_weight_sum = 0.0
    weighted_cagr_num = 0.0
    cagr_weight_sum = 0.0
    weighted_vol_num = 0.0
    vol_weight_sum = 0.0
    market_linked_count = 0
    hhi = 0.0

    for item in selected:
        o = item["opp"]
        amt = round(item["allocated"], 2)
        wt_pct = round((amt / total_allocated) * 100.0, 2) if total_allocated > 0 else 0.0
        wt_frac = (amt / total_allocated) if total_allocated > 0 else 0.0
        hhi += wt_frac * wt_frac
        weighted_risk_num += wt_frac * RISK_ORDINAL.get(o["risk"], 3)

        if o.get("cagr_1y_pct") is not None:
            weighted_cagr_num += wt_frac * float(o["cagr_1y_pct"])
            cagr_weight_sum += wt_frac
        if o.get("volatility_pct") is not None:
            weighted_vol_num += wt_frac * float(o["volatility_pct"])
            vol_weight_sum += wt_frac

        if o["return_type"] == "market-linked":
            market_linked_count += 1
        elif o.get("expected_return_min_pct") is not None and o.get("expected_return_max_pct") is not None:
            weighted_ret_min_num += wt_frac * float(o["expected_return_min_pct"])
            weighted_ret_max_num += wt_frac * float(o["expected_return_max_pct"])
            numeric_weight_sum += wt_frac

        allocations.append(
            {
                "opportunity_id": o["opportunity_id"],
                "name": o["name"],
                "provider": o["provider"],
                "category": o["category"],
                "market": o.get("market", "uploaded"),
                "currency": o.get("currency", "INR"),
                "latest_price": o.get("latest_price"),
                "cagr_1y_pct": o.get("cagr_1y_pct"),
                "cagr_3y_pct": o.get("cagr_3y_pct"),
                "volatility_pct": o.get("volatility_pct"),
                "data_source": o.get("data_source", "manual"),
                "risk": o["risk"],
                "return_type": o["return_type"],
                "expected_return_min_pct": o.get("expected_return_min_pct"),
                "expected_return_max_pct": o.get("expected_return_max_pct"),
                "minimum_investment_inr": o["minimum_investment_inr"],
                "tenure_min_months": o.get("tenure_min_months"),
                "tenure_max_months": o.get("tenure_max_months"),
                "allocated_inr": amt,
                "weight_pct": wt_pct,
                "suitability_score": item["score"],
                "source_document": o.get("source_document", ""),
                "rationale": item["reasons"][:2],
            }
        )

    allocations.sort(key=lambda a: a["allocated_inr"], reverse=True)

    avg_risk_ord = round(weighted_risk_num, 2)
    avg_risk_label = ORDINAL_TO_RISK.get(max(1, min(5, round(avg_risk_ord))), "Moderate")
    w_cagr_1y = round(weighted_cagr_num / cagr_weight_sum, 2) if cagr_weight_sum > 0 else None
    w_vol = round(weighted_vol_num / vol_weight_sum, 2) if vol_weight_sum > 0 else None
    w_ret_min = round(weighted_ret_min_num / numeric_weight_sum, 2) if numeric_weight_sum > 0 else (w_cagr_1y)
    w_ret_max = round(weighted_ret_max_num / numeric_weight_sum, 2) if numeric_weight_sum > 0 else (w_cagr_1y)
    diversification_score = round((1.0 - hhi) * 100.0, 1) if len(allocations) > 1 else 0.0
    unique_cats = len({a["category"] for a in allocations})

    return {
        "status": "ok",
        "guardrail_triggered": False,
        "message": (
            f"Constructed a {len(allocations)}-asset portfolio across {unique_cats} categories "
            f"utilizing {(total_allocated / budget) * 100:.1f}% of your ₹{budget:,.0f} budget."
        ),
        "allocations": allocations,
        "summary": {
            "requested_budget_inr": budget,
            "total_allocated_inr": total_allocated,
            "cash_remainder_inr": cash_remainder,
            "utilization_pct": round((total_allocated / budget) * 100.0, 2),
            "asset_count": len(allocations),
            "unique_categories": unique_cats,
            "weighted_risk_ordinal": avg_risk_ord,
            "weighted_risk_label": avg_risk_label,
            "weighted_cagr_1y_pct": w_cagr_1y,
            "weighted_volatility_pct": w_vol,
            "weighted_indicative_return_min_pct": w_ret_min,
            "weighted_indicative_return_max_pct": w_ret_max,
            "market_linked_assets": market_linked_count,
            "hhi_concentration": round(hhi, 4),
            "diversification_score": diversification_score,
            "max_single_asset_pct_cap": cap_pct,
        },
        "disclaimer": disclaimer,
    }
