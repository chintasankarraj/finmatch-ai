"""
Goal-Based Financial Planner for FinMatch AI.

Reverse-calculates the required monthly SIP and lumpsum investment to reach a
nominal or inflation-adjusted target corpus across Conservative, Base, and
Optimistic return scenarios — strictly informational, never guaranteed.
"""

from __future__ import annotations

from typing import Any, Dict, List


def _required_monthly_sip(shortfall: float, annual_rate_pct: float, months: int) -> float:
    """Annuity-due monthly SIP formula (standard wealth-management convention)."""
    if shortfall <= 0 or months <= 0:
        return 0.0
    r = annual_rate_pct / 100.0 / 12.0
    if r <= 0:
        return shortfall / months
    factor = (((1.0 + r) ** months - 1.0) / r) * (1.0 + r)
    return shortfall / factor if factor > 0 else 0.0


def _required_lumpsum(target: float, annual_rate_pct: float, years: float) -> float:
    if target <= 0 or years <= 0:
        return 0.0
    return target / ((1.0 + annual_rate_pct / 100.0) ** years)


def _infer_risk_from_goal(years: float, expected_return_pct: float) -> str:
    if years <= 1.5 or expected_return_pct <= 7.0:
        return "Low"
    if years <= 3.0 or expected_return_pct <= 8.5:
        return "Low to Moderate"
    if years <= 5.0 or expected_return_pct <= 11.0:
        return "Moderate"
    if years <= 8.0 or expected_return_pct <= 14.0:
        return "Moderate-High"
    return "High"


def _project_yearly(
    current_corpus: float,
    monthly_sip: float,
    annual_rate_pct: float,
    years: int,
    target_amount: float,
) -> List[Dict[str, Any]]:
    r = annual_rate_pct / 100.0 / 12.0
    points: List[Dict[str, Any]] = []
    balance = current_corpus
    invested = current_corpus

    points.append(
        {
            "year": 0,
            "invested_inr": round(invested, 0),
            "total_inr": round(balance, 0),
            "target_inr": round(target_amount, 0),
        }
    )
    for y in range(1, years + 1):
        for _ in range(12):
            balance = (balance + monthly_sip) * (1.0 + r)
            invested += monthly_sip
        points.append(
            {
                "year": y,
                "invested_inr": round(invested, 0),
                "total_inr": round(balance, 0),
                "target_inr": round(target_amount, 0),
            }
        )
    return points


def build_goal_plan(
    target_amount_inr: float,
    years: int,
    expected_return_pct: float = 10.5,
    current_corpus_inr: float = 0.0,
    inflation_pct: float = 6.0,
    adjust_for_inflation: bool = True,
    goal_name: str = "Financial Goal",
) -> Dict[str, Any]:
    target_nom = max(1000.0, float(target_amount_inr))
    yrs = max(1, min(40, int(years)))
    months = yrs * 12
    corpus = max(0.0, float(current_corpus_inr))
    infl = max(0.0, min(20.0, float(inflation_pct)))
    base_rate = max(1.0, min(30.0, float(expected_return_pct)))

    effective_target = (
        target_nom * ((1.0 + infl / 100.0) ** yrs) if adjust_for_inflation else target_nom
    )

    def _scenario(label: str, rate: float) -> Dict[str, Any]:
        rate = max(0.5, min(30.0, round(rate, 2)))
        fv_corpus = corpus * ((1.0 + rate / 100.0) ** yrs)
        shortfall = max(0.0, effective_target - fv_corpus)
        sip = _required_monthly_sip(shortfall, rate, months)
        lump = max(0.0, _required_lumpsum(effective_target, rate, yrs) - corpus)
        total_invested = corpus + sip * months
        est_gain = max(0.0, effective_target - total_invested)
        return {
            "label": label,
            "annual_return_pct": rate,
            "future_value_of_existing_inr": round(fv_corpus, 0),
            "shortfall_inr": round(shortfall, 0),
            "required_monthly_sip_inr": round(sip, 0),
            "required_lumpsum_inr": round(lump, 0),
            "total_invested_inr": round(total_invested, 0),
            "estimated_gain_inr": round(est_gain, 0),
            "already_funded": shortfall <= 0,
        }

    conservative = _scenario("Conservative", max(0.5, base_rate - 2.0))
    base = _scenario("Base", base_rate)
    optimistic = _scenario("Optimistic", min(30.0, base_rate + 2.0))

    yearly_projection = _project_yearly(
        current_corpus=corpus,
        monthly_sip=base["required_monthly_sip_inr"],
        annual_rate_pct=base_rate,
        years=yrs,
        target_amount=effective_target,
    )

    rec_risk = _infer_risk_from_goal(yrs, base_rate)
    # Suggest a sensible initial portfolio budget based on existing corpus or 12 months of SIP
    suggested_budget = int(max(10000, round(corpus if corpus >= 10000 else base["required_monthly_sip_inr"] * 12, -3)))
    suggested_query = (
        f"I have ₹{suggested_budget:,}, prefer {rec_risk.lower()} risk, "
        f"and can stay invested for {yrs} years."
    )

    return {
        "goal_name": goal_name.strip() or "Financial Goal",
        "years": yrs,
        "months": months,
        "nominal_target_inr": round(target_nom, 0),
        "inflation_adjusted_target_inr": round(effective_target, 0),
        "adjust_for_inflation": adjust_for_inflation,
        "inflation_pct": infl,
        "current_corpus_inr": round(corpus, 0),
        "base_return_pct": base_rate,
        "recommended_risk": rec_risk,
        "suggested_portfolio_budget_inr": suggested_budget,
        "suggested_tenure_months": min(120, yrs * 12),
        "suggested_query": suggested_query,
        "scenarios": {
            "conservative": conservative,
            "base": base,
            "optimistic": optimistic,
        },
        "yearly_projection": yearly_projection,
        "disclaimer": (
            "Goal projections use standard compounding math with assumed rates of return. "
            "Actual market returns fluctuate and are NEVER guaranteed. Informational planning only."
        ),
    }
