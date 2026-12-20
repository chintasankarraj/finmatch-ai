"""
India Fixed Deposit, RBI Treasury Bill & Live Liquid Fund Comparison Reference.

Clearly distinguishes:
  - Live market-linked Liquid / Gilt funds (pulled dynamically from SQLite / AMFI / Yahoo)
  - Indicative reference rates for major Bank FDs & RBI T-Bills (labeled clearly as
    reference benchmarks — verify live issuer rates before investing).

Computes exact post-tax effective yield across Indian income tax slabs.
"""

from __future__ import annotations

from typing import Any, Dict, List

from src.database import FinMatchDB

# Clearly labeled indicative reference benchmarks (NOT fake live API data)
REFERENCE_FIXED_INCOME: List[Dict[str, Any]] = [
    {
        "id": "REF-TBILL-91D",
        "name": "RBI Treasury Bill — 91 Day",
        "provider": "Reserve Bank of India",
        "type": "T-Bill (Indicative)",
        "tenure_label": "3 months",
        "pre_tax_rate_pct": 6.45,
        "min_investment_inr": 10000,
        "risk": "Low",
        "is_live": False,
        "source_note": "Indicative reference yield — verify latest RBI Retail Direct auction.",
    },
    {
        "id": "REF-TBILL-182D",
        "name": "RBI Treasury Bill — 182 Day",
        "provider": "Reserve Bank of India",
        "type": "T-Bill (Indicative)",
        "tenure_label": "6 months",
        "pre_tax_rate_pct": 6.55,
        "min_investment_inr": 10000,
        "risk": "Low",
        "is_live": False,
        "source_note": "Indicative reference yield — verify latest RBI Retail Direct auction.",
    },
    {
        "id": "REF-TBILL-364D",
        "name": "RBI Treasury Bill — 364 Day",
        "provider": "Reserve Bank of India",
        "type": "T-Bill (Indicative)",
        "tenure_label": "12 months",
        "pre_tax_rate_pct": 6.60,
        "min_investment_inr": 10000,
        "risk": "Low",
        "is_live": False,
        "source_note": "Indicative reference yield — verify latest RBI Retail Direct auction.",
    },
    {
        "id": "REF-FD-SBI-1Y",
        "name": "SBI Retail Fixed Deposit (1–2 Yr)",
        "provider": "State Bank of India",
        "type": "Bank FD (Indicative)",
        "tenure_label": "12–24 months",
        "pre_tax_rate_pct": 6.80,
        "min_investment_inr": 1000,
        "risk": "Low",
        "is_live": False,
        "source_note": "General citizen reference slab — verify official SBI card rate.",
    },
    {
        "id": "REF-FD-HDFC-1Y",
        "name": "HDFC Bank Fixed Deposit (15–18 Mo)",
        "provider": "HDFC Bank",
        "type": "Bank FD (Indicative)",
        "tenure_label": "15–18 months",
        "pre_tax_rate_pct": 7.05,
        "min_investment_inr": 5000,
        "risk": "Low",
        "is_live": False,
        "source_note": "General citizen reference slab — verify official HDFC Bank card rate.",
    },
    {
        "id": "REF-FD-ICICI-1Y",
        "name": "ICICI Bank Fixed Deposit (15–18 Mo)",
        "provider": "ICICI Bank",
        "type": "Bank FD (Indicative)",
        "tenure_label": "15–18 months",
        "pre_tax_rate_pct": 7.00,
        "min_investment_inr": 10000,
        "risk": "Low",
        "is_live": False,
        "source_note": "General citizen reference slab — verify official ICICI Bank card rate.",
    },
    {
        "id": "REF-POTD-1Y",
        "name": "Post Office Time Deposit (1 Yr)",
        "provider": "India Post (GoI)",
        "type": "Small Savings (Indicative)",
        "tenure_label": "12 months",
        "pre_tax_rate_pct": 6.90,
        "min_investment_inr": 1000,
        "risk": "Low",
        "is_live": False,
        "source_note": "Quarterly GoI reference rate — verify latest Finance Ministry notification.",
    },
]


def get_fixed_income_comparison(
    db: FinMatchDB, income_slab_pct: float = 20.0, amount_inr: float = 100000.0
) -> Dict[str, Any]:
    slab = max(0.0, min(42.0, float(income_slab_pct)))
    amt = max(1000.0, float(amount_inr))
    tax_mult = 1.0 - (slab / 100.0)

    rows: List[Dict[str, Any]] = []

    # 1. Indicative FD / T-Bill reference rows
    for item in REFERENCE_FIXED_INCOME:
        pre = float(item["pre_tax_rate_pct"])
        post = round(pre * tax_mult, 2)
        rows.append(
            {
                **item,
                "post_tax_rate_pct": post,
                "net_annual_income_inr": round(amt * (post / 100.0), 0),
                "volatility_pct": 0.0,
            }
        )

    # 2. Live Liquid / Gilt / Treasury / Conservative Hybrid instruments from SQLite
    for o in db.list_opportunities(include_meta=True):
        cat_low = f"{o.get('category', '')} {o.get('name', '')}".lower()
        if any(k in cat_low for k in ("liquid", "gilt", "treasury", "short term", "bond", "fixed deposit")):
            pre = o.get("cagr_1y_pct")
            if pre is None:
                pre = o.get("expected_return_max_pct")
            if pre is None:
                continue
            pre_f = float(pre)
            post_f = round(pre_f * tax_mult, 2) if pre_f > 0 else round(pre_f, 2)
            rows.append(
                {
                    "id": o["opportunity_id"],
                    "name": o["name"],
                    "provider": o["provider"],
                    "type": "Live Market-Linked",
                    "tenure_label": "Open-ended / Daily",
                    "pre_tax_rate_pct": round(pre_f, 2),
                    "post_tax_rate_pct": post_f,
                    "net_annual_income_inr": round(amt * (post_f / 100.0), 0),
                    "min_investment_inr": o["minimum_investment_inr"],
                    "risk": o["risk"],
                    "volatility_pct": o.get("volatility_pct"),
                    "is_live": True,
                    "source_note": f"Live trailing 1Y CAGR via {o.get('data_source')} (as of {o.get('price_date')}). NOT guaranteed.",
                }
            )

    rows.sort(key=lambda r: r["post_tax_rate_pct"], reverse=True)
    return {
        "income_slab_pct": slab,
        "amount_inr": amt,
        "count": len(rows),
        "items": rows,
        "disclaimer": (
            "Bank FD, RBI T-Bill, and India Post rates shown are indicative reference benchmarks — "
            "verify official issuer rates before investing. Live funds show trailing 1Y CAGRs (market-linked, NOT guaranteed). "
            "All short-duration debt, FD, and T-Bill interest is modeled at your selected marginal income tax slab."
        ),
    }
