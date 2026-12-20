"""
Portfolio Overlap & India Tax-Aware Estimator (FY 2024–25+ Union Budget Rules).

Provides:
  1. Overlap & Concentration Warnings (duplicate category/index exposure, single-provider weight)
  2. Illustrative Capital Gains Tax Estimate (STCG / LTCG / Slab / ELSS 80C flag)

Note: Strictly educational/informational estimates — consult a qualified tax advisor
for exact filing obligations.
"""

from __future__ import annotations

from typing import Any, Dict, List

EQUITY_LTCG_EXEMPTION_INR = 125_000.0
ELSS_80C_CAP_INR = 150_000.0


def _classify_tax_bucket(item: Dict[str, Any]) -> str:
    cat = str(item.get("category", "")).lower()
    mkt = str(item.get("market", "")).lower()
    name = str(item.get("name", "")).lower()

    if mkt == "global_us":
        return "us_foreign"
    if "gold" in cat or "gold" in name:
        return "gold_etf"
    if any(k in cat for k in ("liquid", "gilt", "debt", "bond", "fixed deposit", "treasury", "corporate debt")):
        return "debt_slab"
    if "conservative hybrid" in cat:
        return "debt_slab"
    if "elss" in cat or "elss" in name or "tax saver" in name:
        return "indian_equity_elss"
    return "indian_equity"


def _estimate_item_tax(
    bucket: str,
    estimated_gain: float,
    holding_months: int,
    slab_rate_pct: float,
    equity_exemption_remaining: float,
) -> Dict[str, Any]:
    if estimated_gain <= 0:
        return {
            "tax_bucket": bucket,
            "regime_label": "No Gain",
            "tax_rate_pct": 0.0,
            "exemption_used_inr": 0.0,
            "tax_inr": 0.0,
            "remaining_exemption_inr": equity_exemption_remaining,
            "note": "No capital gain estimated for this holding.",
        }

    if bucket in ("indian_equity", "indian_equity_elss"):
        if holding_months <= 12:
            rate = 20.0
            tax = estimated_gain * (rate / 100.0)
            return {
                "tax_bucket": bucket,
                "regime_label": "STCG (≤12m)",
                "tax_rate_pct": rate,
                "exemption_used_inr": 0.0,
                "tax_inr": round(tax, 0),
                "remaining_exemption_inr": equity_exemption_remaining,
                "note": "Equity STCG taxed at 20%." + (" ELSS has a 36-month mandatory lock-in." if bucket == "indian_equity_elss" else ""),
            }
        # LTCG > 12 months
        exempt_used = min(estimated_gain, equity_exemption_remaining)
        taxable = max(0.0, estimated_gain - exempt_used)
        rate = 12.5
        tax = taxable * (rate / 100.0)
        return {
            "tax_bucket": bucket,
            "regime_label": "LTCG (>12m)",
            "tax_rate_pct": rate,
            "exemption_used_inr": round(exempt_used, 0),
            "tax_inr": round(tax, 0),
            "remaining_exemption_inr": max(0.0, equity_exemption_remaining - exempt_used),
            "note": "12.5% above ₹1.25L annual equity LTCG exemption." + (" Eligible for Sec 80C (Old Regime)." if bucket == "indian_equity_elss" else ""),
        }

    if bucket == "gold_etf":
        if holding_months > 12:
            rate = 12.5
            label = "Gold LTCG (>12m)"
        else:
            rate = slab_rate_pct
            label = f"Gold STCG (Slab {rate:.0f}%)"
        return {
            "tax_bucket": bucket,
            "regime_label": label,
            "tax_rate_pct": rate,
            "exemption_used_inr": 0.0,
            "tax_inr": round(estimated_gain * (rate / 100.0), 0),
            "remaining_exemption_inr": equity_exemption_remaining,
            "note": "Listed Gold ETF taxed at 12.5% after 12m, else slab rate.",
        }

    if bucket == "us_foreign":
        if holding_months > 24:
            rate = 12.5
            label = "Foreign LTCG (>24m)"
        else:
            rate = slab_rate_pct
            label = f"Foreign STCG (Slab {rate:.0f}%)"
        return {
            "tax_bucket": bucket,
            "regime_label": label,
            "tax_rate_pct": rate,
            "exemption_used_inr": 0.0,
            "tax_inr": round(estimated_gain * (rate / 100.0), 0),
            "remaining_exemption_inr": equity_exemption_remaining,
            "note": "Foreign holdings >24m at 12.5% LTCG. Disclose under Schedule FA.",
        }

    # Debt / Liquid / Gilt / FD slab rate
    rate = slab_rate_pct
    return {
        "tax_bucket": bucket,
        "regime_label": f"Income Slab ({rate:.0f}%)",
        "tax_rate_pct": rate,
        "exemption_used_inr": 0.0,
        "tax_inr": round(estimated_gain * (rate / 100.0), 0),
        "remaining_exemption_inr": equity_exemption_remaining,
        "note": "Debt/liquid/FD gains taxed at investor's marginal income tax slab.",
    }


def analyze_portfolio_tax_and_overlap(
    allocations: List[Dict[str, Any]],
    holding_months: int = 24,
    income_slab_pct: float = 20.0,
) -> Dict[str, Any]:
    """
    Takes Portfolio Builder allocations and computes:
      - Pre-tax vs post-tax illustrative gain & effective tax drag
      - ELSS 80C tax-saver detection
      - Overlap warnings (duplicate categories, Nifty index overlap, provider concentration)
    """
    months = max(1, min(240, int(holding_months)))
    years = months / 12.0
    slab = max(0.0, min(42.0, float(income_slab_pct)))

    exemption_left = EQUITY_LTCG_EXEMPTION_INR
    total_allocated = 0.0
    total_gross_gain = 0.0
    total_tax = 0.0
    elss_allocated = 0.0
    items_out: List[Dict[str, Any]] = []

    cat_weights: Dict[str, List[str]] = {}
    prov_weights: Dict[str, float] = {}
    nifty_funds: List[str] = []

    for a in allocations:
        amt = float(a.get("allocated_inr", 0))
        wt = float(a.get("weight_pct", 0))
        total_allocated += amt

        cat = str(a.get("category", "Other"))
        prov = str(a.get("provider", "Unknown"))
        cat_weights.setdefault(cat, []).append(str(a.get("name", a.get("opportunity_id", ""))))
        prov_weights[prov] = prov_weights.get(prov, 0.0) + wt
        if "nifty 50" in str(a.get("name", "")).lower() or "niftybees" in str(a.get("name", "")).lower():
            nifty_funds.append(str(a.get("name", "")))

        # Use positive historical CAGR if available, else 8% neutral illustration
        raw_rate = a.get("cagr_3y_pct") if a.get("cagr_3y_pct") is not None else a.get("cagr_1y_pct")
        if raw_rate is None:
            raw_rate = a.get("expected_return_max_pct")
        est_rate = max(0.0, min(22.0, float(raw_rate))) if raw_rate is not None else 7.5
        future_val = amt * ((1.0 + est_rate / 100.0) ** years)
        gross_gain = max(0.0, future_val - amt)

        bucket = _classify_tax_bucket(a)
        if bucket == "indian_equity_elss":
            elss_allocated += amt

        tax_info = _estimate_item_tax(bucket, gross_gain, months, slab, exemption_left)
        exemption_left = tax_info["remaining_exemption_inr"]
        total_gross_gain += gross_gain
        total_tax += tax_info["tax_inr"]

        items_out.append(
            {
                "opportunity_id": a.get("opportunity_id"),
                "name": a.get("name"),
                "allocated_inr": round(amt, 0),
                "assumed_rate_pct": round(est_rate, 2),
                "gross_gain_inr": round(gross_gain, 0),
                "tax_inr": tax_info["tax_inr"],
                "net_gain_inr": round(gross_gain - tax_info["tax_inr"], 0),
                "regime_label": tax_info["regime_label"],
                "exemption_used_inr": tax_info["exemption_used_inr"],
                "note": tax_info["note"],
            }
        )

    # Overlap & Concentration warnings
    warnings: List[Dict[str, str]] = []
    if len(nifty_funds) >= 2:
        warnings.append(
            {
                "severity": "high",
                "title": "Duplicate Nifty 50 Exposure",
                "detail": f"Multiple Nifty 50 trackers selected ({', '.join(f.split(' - ')[0] for f in nifty_funds)}). Consider consolidating into one to reduce redundancy.",
            }
        )
    for cat, names in cat_weights.items():
        if len(names) >= 2:
            warnings.append(
                {
                    "severity": "medium",
                    "title": f"Category Overlap: {cat}",
                    "detail": f"{len(names)} holdings share the '{cat}' category ({', '.join(n.split(' - ')[0][:28] for n in names)}).",
                }
            )
    for prov, wt in prov_weights.items():
        if wt >= 45.0:
            warnings.append(
                {
                    "severity": "medium",
                    "title": f"Provider Concentration: {prov}",
                    "detail": f"{wt:.1f}% of the portfolio is with a single provider/exchange ({prov}).",
                }
            )
    if elss_allocated > 0 and months < 36:
        warnings.append(
            {
                "severity": "high",
                "title": "ELSS 3-Year Lock-In Conflict",
                "detail": f"₹{elss_allocated:,.0f} allocated to ELSS tax-saver funds requires a mandatory 36-month lock-in, longer than your {months}-month horizon.",
            }
        )

    elss_80c_eligible = min(elss_allocated, ELSS_80C_CAP_INR)
    est_80c_savings = round(elss_80c_eligible * (slab / 100.0), 0) if elss_80c_eligible > 0 else 0.0

    net_gain = total_gross_gain - total_tax
    eff_tax_rate = round((total_tax / total_gross_gain) * 100.0, 1) if total_gross_gain > 0 else 0.0

    return {
        "holding_months": months,
        "income_slab_pct": slab,
        "summary": {
            "total_allocated_inr": round(total_allocated, 0),
            "gross_gain_inr": round(total_gross_gain, 0),
            "estimated_tax_inr": round(total_tax, 0),
            "net_post_tax_gain_inr": round(net_gain, 0),
            "effective_tax_rate_pct": eff_tax_rate,
            "equity_ltcg_exemption_used_inr": round(EQUITY_LTCG_EXEMPTION_INR - exemption_left, 0),
            "elss_80c_eligible_inr": round(elss_80c_eligible, 0),
            "elss_estimated_80c_savings_inr": est_80c_savings,
        },
        "overlap_warnings": warnings,
        "items": items_out,
        "disclaimer": (
            "Illustrative India tax estimate based on FY 2024–25+ capital gains rules "
            "(20% Equity STCG, 12.5% Equity LTCG > ₹1.25L exemption, slab rate on debt). "
            "Assumes historical/indicative growth for estimation only — consult a CA for actual tax filing."
        ),
    }
