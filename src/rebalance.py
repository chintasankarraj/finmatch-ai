"""
Zero-Token Portfolio Rebalancer & Macro Stress Tester.

Pure quantitative math — zero LLM calls, zero external API dependencies.
"""

from __future__ import annotations

from typing import Any, Dict, List

STRESS_SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "equity_crash",
        "name": "Equity Drawdown (-20%)",
        "description": "Sharp broad equity sell-off; safe cash holds steady, gold cushions mildly.",
        "shocks": {"equity": -20.0, "tech": -26.0, "gold": 5.0, "debt": 1.0, "cash": 0.0, "hybrid": -11.0, "us_equity": -18.0},
    },
    {
        "id": "global_recession",
        "name": "Global Recession",
        "description": "US equities -25%, Indian equities -18%, Gold rallies +18%, USD strengthens +5% (helps US assets in INR).",
        "shocks": {"equity": -18.0, "tech": -28.0, "gold": 18.0, "debt": 4.0, "cash": 0.5, "hybrid": -9.0, "us_equity": -20.0},
    },
    {
        "id": "inflation_spike",
        "name": "Inflation & Rate Spike",
        "description": "Sticky inflation lifts Gold (+15%) and Cash while pressuring long-duration Debt & Equities.",
        "shocks": {"equity": -10.0, "tech": -15.0, "gold": 15.0, "debt": -3.5, "cash": 1.0, "hybrid": -5.5, "us_equity": -9.0},
    },
    {
        "id": "inr_strengthens",
        "name": "Strong INR Shock (-6% USD)",
        "description": "Rupee appreciates 6% against USD, reducing INR value of unhedged global/US holdings and gold.",
        "shocks": {"equity": 1.5, "tech": -5.5, "gold": -4.5, "debt": 0.5, "cash": 0.0, "hybrid": 0.5, "us_equity": -6.0},
    },
    {
        "id": "growth_rally",
        "name": "Bull / Tech Rally",
        "description": "Risk-on expansion led by US Tech (+25%) and Indian Equities (+16%), mild pullback in Gold.",
        "shocks": {"equity": 16.0, "tech": 25.0, "gold": -5.0, "debt": 1.5, "cash": 0.5, "hybrid": 10.0, "us_equity": 18.0},
    },
]


def _classify_asset_driver(item: Dict[str, Any]) -> str:
    cat = str(item.get("category", "")).lower()
    name = str(item.get("name", "")).lower()
    mkt = str(item.get("market", "")).lower()

    if "gold" in cat or "gold" in name or "gld" in name:
        return "gold"
    if any(k in cat for k in ("liquid", "treasury", "cash", "sgov")):
        return "cash"
    if any(k in cat for k in ("gilt", "bond", "debt", "fixed deposit", "conservative hybrid")):
        return "debt"
    if "tech" in cat or any(k in name for k in ("nvidia", "apple", "microsoft", "alphabet", "qqq", "itbees")):
        return "tech"
    if "hybrid" in cat:
        return "hybrid"
    if mkt == "global_us":
        return "us_equity"
    return "equity"


def run_stress_test(allocations: List[Dict[str, Any]]) -> Dict[str, Any]:
    total_val = sum(float(a.get("allocated_inr", 0)) for a in allocations)
    if total_val <= 0:
        return {"total_value_inr": 0, "scenarios": []}

    results: List[Dict[str, Any]] = []
    for sc in STRESS_SCENARIOS:
        total_delta = 0.0
        impacts: List[Dict[str, Any]] = []
        for a in allocations:
            val = float(a.get("allocated_inr", 0))
            driver = _classify_asset_driver(a)
            shock_pct = float(sc["shocks"].get(driver, 0.0))
            delta_inr = val * (shock_pct / 100.0)
            total_delta += delta_inr
            impacts.append(
                {
                    "opportunity_id": a.get("opportunity_id"),
                    "name": str(a.get("name", "")).split(" - ")[0],
                    "driver": driver,
                    "shock_pct": shock_pct,
                    "delta_inr": round(delta_inr, 0),
                }
            )
        impacts.sort(key=lambda x: x["delta_inr"])
        results.append(
            {
                "id": sc["id"],
                "name": sc["name"],
                "description": sc["description"],
                "portfolio_delta_inr": round(total_delta, 0),
                "portfolio_delta_pct": round((total_delta / total_val) * 100.0, 2),
                "stressed_value_inr": round(total_val + total_delta, 0),
                "worst_hit": impacts[0] if impacts else None,
                "best_cushion": impacts[-1] if impacts else None,
            }
        )

    return {
        "total_value_inr": round(total_val, 0),
        "scenarios": results,
        "disclaimer": (
            "Hypothetical sensitivity scenarios based on simplified asset-class shocks — "
            "NOT forecasts or guarantees."
        ),
    }


def compute_rebalance_plan(
    holdings: List[Dict[str, Any]],
    new_cash_inr: float = 0.0,
    drift_threshold_pct: float = 3.0,
) -> Dict[str, Any]:
    """
    Input holdings: list of {name, current_value_inr, target_weight_pct}.
    Normalizes target weights to 100% and computes exact BUY/SELL/HOLD trades.
    """
    if not holdings:
        return {"status": "empty", "trades": []}

    current_total = sum(max(0.0, float(h.get("current_value_inr", 0))) for h in holdings)
    cash_in = max(0.0, float(new_cash_inr))
    future_total = current_total + cash_in
    if future_total <= 0:
        return {"status": "empty", "trades": []}

    target_sum = sum(max(0.0, float(h.get("target_weight_pct", 0))) for h in holdings)
    if target_sum <= 0:
        target_sum = float(len(holdings))
        norm_targets = [100.0 / len(holdings)] * len(holdings)
    else:
        norm_targets = [(max(0.0, float(h.get("target_weight_pct", 0))) / target_sum) * 100.0 for h in holdings]

    trades: List[Dict[str, Any]] = []
    total_buy = 0.0
    total_sell = 0.0
    thr = max(0.0, float(drift_threshold_pct))

    for h, t_wt in zip(holdings, norm_targets):
        cur_val = max(0.0, float(h.get("current_value_inr", 0)))
        cur_wt = (cur_val / current_total * 100.0) if current_total > 0 else 0.0
        target_val = future_total * (t_wt / 100.0)
        diff = target_val - cur_val
        drift_pct = cur_wt - t_wt

        if abs(drift_pct) < thr and cash_in == 0:
            action = "HOLD"
            trade_amt = 0.0
        elif diff > 100:
            action = "BUY"
            trade_amt = round(diff, 0)
            total_buy += trade_amt
        elif diff < -100:
            action = "SELL"
            trade_amt = round(abs(diff), 0)
            total_sell += trade_amt
        else:
            action = "HOLD"
            trade_amt = 0.0

        trades.append(
            {
                "name": str(h.get("name", "Asset")),
                "current_value_inr": round(cur_val, 0),
                "current_weight_pct": round(cur_wt, 1),
                "target_weight_pct": round(t_wt, 1),
                "drift_pct": round(drift_pct, 1),
                "target_value_inr": round(target_val, 0),
                "action": action,
                "trade_amount_inr": trade_amt,
            }
        )

    return {
        "status": "ok",
        "current_total_inr": round(current_total, 0),
        "new_cash_inr": round(cash_in, 0),
        "future_total_inr": round(future_total, 0),
        "total_buy_inr": round(total_buy, 0),
        "total_sell_inr": round(total_sell, 0),
        "drift_threshold_pct": thr,
        "trades": trades,
    }
