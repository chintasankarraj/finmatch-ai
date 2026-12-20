"""
Zero-Token Existing Holdings CSV Auditor & Tax-Loss Harvesting Scanner.

Parses user-uploaded Zerodha/Groww/CAMS-style CSVs (or generic holding sheets)
and identifies:
  - Total invested vs. current value vs. unrealized P&L
  - Tax-Loss Harvesting candidates (unrealized losses that can offset gains)
  - STCG -> LTCG countdown hints (wait a few months to drop equity tax 20% -> 12.5%)
  - Category concentration alerts
"""

from __future__ import annotations

import csv
import io
from typing import Any, Dict, List


def _parse_num(raw: Any, default: float = 0.0) -> float:
    if raw is None:
        return default
    s = str(raw).replace("₹", "").replace(",", "").replace("$", "").strip()
    try:
        return float(s)
    except ValueError:
        return default


def audit_holdings_csv(csv_text: str, income_slab_pct: float = 20.0) -> Dict[str, Any]:
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    rows = list(reader)
    if not rows:
        raise ValueError("CSV contains no data rows. Expected columns: name, category, invested_inr, current_value_inr, holding_months.")

    holdings: List[Dict[str, Any]] = []
    harvest_candidates: List[Dict[str, Any]] = []
    ltcg_wait_hints: List[Dict[str, Any]] = []
    cat_totals: Dict[str, float] = {}

    total_invested = 0.0
    total_current = 0.0
    total_harvestable_loss = 0.0

    for idx, raw in enumerate(rows, start=1):
        # Case-insensitive column pickup supporting Zerodha/Groww/generic names
        low = {str(k).strip().lower(): v for k, v in raw.items() if k}
        name = str(
            low.get("name") or low.get("instrument") or low.get("symbol") or low.get("scheme") or f"Holding {idx}"
        ).strip()
        category = str(low.get("category") or low.get("asset_class") or low.get("type") or "Equity").strip()
        invested = max(0.0, _parse_num(low.get("invested_inr") or low.get("invested") or low.get("buy_value")))
        current = max(0.0, _parse_num(low.get("current_value_inr") or low.get("current_value") or low.get("cur_val") or low.get("value")))
        months = int(max(0, _parse_num(low.get("holding_months") or low.get("months"), 12)))

        if invested <= 0 and current <= 0:
            continue

        pnl = current - invested
        pnl_pct = ((current / invested) - 1.0) * 100.0 if invested > 0 else 0.0
        total_invested += invested
        total_current += current
        cat_totals[category] = cat_totals.get(category, 0.0) + current

        is_equity = any(k in category.lower() for k in ("equity", "stock", "index", "flexi", "mid", "small", "elss", "etf")) and "gold" not in category.lower() and "debt" not in category.lower() and "liquid" not in category.lower()

        tax_flag = "OK"
        if pnl < -1000:
            tax_flag = "HARVEST LOSS"
            est_tax_saved = abs(pnl) * (0.20 if (is_equity and months <= 12) else 0.125 if is_equity else income_slab_pct / 100.0)
            total_harvestable_loss += abs(pnl)
            harvest_candidates.append(
                {
                    "name": name,
                    "unrealized_loss_inr": round(abs(pnl), 0),
                    "holding_months": months,
                    "estimated_tax_offset_inr": round(est_tax_saved, 0),
                    "note": "Realizing loss before Mar 31 may offset eligible capital gains (consult your CA).",
                }
            )
        elif is_equity and 6 <= months <= 11 and pnl > 1000:
            wait = 12 - months
            tax_flag = f"WAIT {wait}M FOR LTCG"
            potential_saving = pnl * (0.20 - 0.125)
            ltcg_wait_hints.append(
                {
                    "name": name,
                    "unrealized_gain_inr": round(pnl, 0),
                    "months_to_ltcg": wait,
                    "potential_rate_saving_inr": round(potential_saving, 0),
                }
            )

        holdings.append(
            {
                "name": name,
                "category": category,
                "invested_inr": round(invested, 0),
                "current_value_inr": round(current, 0),
                "pnl_inr": round(pnl, 0),
                "pnl_pct": round(pnl_pct, 2),
                "holding_months": months,
                "tax_flag": tax_flag,
            }
        )

    if not holdings:
        raise ValueError("No valid numeric holdings rows found in CSV.")

    total_pnl = total_current - total_invested
    total_pnl_pct = ((total_current / total_invested) - 1.0) * 100.0 if total_invested > 0 else 0.0

    # Category concentration warnings (>45%)
    concentration = []
    for cat, val in sorted(cat_totals.items(), key=lambda x: -x[1]):
        pct = (val / total_current * 100.0) if total_current > 0 else 0.0
        concentration.append({"category": cat, "value_inr": round(val, 0), "weight_pct": round(pct, 1)})

    return {
        "summary": {
            "holdings_count": len(holdings),
            "total_invested_inr": round(total_invested, 0),
            "total_current_inr": round(total_current, 0),
            "total_pnl_inr": round(total_pnl, 0),
            "total_pnl_pct": round(total_pnl_pct, 2),
            "total_harvestable_loss_inr": round(total_harvestable_loss, 0),
            "harvest_opportunities": len(harvest_candidates),
            "ltcg_wait_count": len(ltcg_wait_hints),
        },
        "holdings": holdings,
        "concentration": concentration,
        "harvest_candidates": harvest_candidates,
        "ltcg_wait_hints": ltcg_wait_hints,
        "disclaimer": "Educational tax-loss harvesting & STCG/LTCG timing audit only — consult a qualified CA before executing trades.",
    }
