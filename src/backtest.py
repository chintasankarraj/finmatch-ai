"""
Real Historical Backtester & Benchmark Comparison Engine.

Fetches full aligned historical price/NAV series directly from AMFI (api.mfapi.in)
and Yahoo Finance v8 Chart API (with lightweight TTL caching), then computes:
  - Growth of initial investment (e.g. ₹1,00,000) vs. benchmark
  - Total Return %, Annualized CAGR %, Annualized Volatility %
  - Sharpe Ratio, Max Drawdown %, Beta, Alpha %, Correlation vs. benchmark
  - Underwater Drawdown curves & Pairwise Correlation Matrix

Zero paid API keys. Zero fabricated numbers.
"""

from __future__ import annotations

import concurrent.futures
import json
import math
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from src.database import FinMatchDB

USER_AGENT = "Mozilla/5.0 (FinMatchAI/2.1; Historical Backtester)"
_SERIES_CACHE: Dict[str, Tuple[float, List[Tuple[str, float]], str]] = {}
_CACHE_TTL_SECONDS = 900  # 15 minutes

BENCHMARKS = [
    {"symbol": "NIFTYBEES.NS", "label": "Nifty 50 (NIFTYBEES)"},
    {"symbol": "SPY", "label": "S&P 500 (SPY)"},
    {"symbol": "GOLDBEES.NS", "label": "Gold (GOLDBEES)"},
    {"symbol": "LIQUIDBEES.NS", "label": "Liquid / Cash (LIQUIDBEES)"},
]

PERIOD_DAYS = {
    "1y": 366,
    "3y": 365 * 3 + 2,
    "5y": 365 * 5 + 3,
}


def _http_get_json(url: str, timeout: int = 14) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_historical_series(
    symbol: str, data_source: str = "yahoo_finance", display_name: Optional[str] = None
) -> Tuple[List[Tuple[str, float]], str]:
    """
    Returns sorted list of (YYYY-MM-DD, positive_close_price) and display name.
    Cached in memory for 15 minutes for snappy interactive backtesting.
    """
    cache_key = f"{data_source}:{symbol}"
    now = time.time()
    cached = _SERIES_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
        return cached[1], cached[2]

    series_map: Dict[str, float] = {}
    name = display_name or symbol

    if data_source == "amfi_mfapi":
        payload = _http_get_json(f"https://api.mfapi.in/mf/{int(symbol)}")
        meta = payload.get("meta") or {}
        name = display_name or str(meta.get("scheme_name") or f"MF-{symbol}")
        for row in payload.get("data") or []:
            try:
                dt = datetime.strptime(row["date"], "%d-%m-%Y").strftime("%Y-%m-%d")
                nav = float(row["nav"])
                if nav > 0:
                    series_map[dt] = nav
            except (KeyError, ValueError, TypeError):
                continue
    else:
        encoded = urllib.parse.quote(symbol.strip().upper(), safe="")
        payload = _http_get_json(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?range=5y&interval=1d"
        )
        results = (payload.get("chart") or {}).get("result") or []
        if not results:
            raise ValueError(f"No historical series found for '{symbol}'.")
        res = results[0]
        meta = res.get("meta") or {}
        name = display_name or str(meta.get("shortName") or meta.get("longName") or symbol)
        ts_list = res.get("timestamp") or []
        closes = ((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
        for ts, c in zip(ts_list, closes):
            if ts is not None and c is not None and float(c) > 0:
                dt = datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
                series_map[dt] = float(c)

    ordered = sorted(series_map.items(), key=lambda x: x[0])
    if len(ordered) < 10:
        raise ValueError(f"Insufficient historical data points for '{symbol}'.")
    # Bound in-memory cache size for low-RAM cloud containers
    if len(_SERIES_CACHE) >= 128:
        expired = [k for k, v in _SERIES_CACHE.items() if (now - v[0]) >= _CACHE_TTL_SECONDS]
        for k in expired:
            _SERIES_CACHE.pop(k, None)
        if len(_SERIES_CACHE) >= 128:
            oldest_key = min(_SERIES_CACHE, key=lambda k: _SERIES_CACHE[k][0])
            _SERIES_CACHE.pop(oldest_key, None)
    _SERIES_CACHE[cache_key] = (now, ordered, name)
    return ordered, name


def _align_forward_fill(
    all_series: Dict[str, List[Tuple[str, float]]],
    cutoff_date: str,
) -> Tuple[List[str], Dict[str, List[float]]]:
    """
    Aligns multiple dated price series onto a common trading calendar within
    cutoff_date using forward-fill starting from the latest first-available date
    so cross-market (India MF + NSE + US) backtests compare exact overlapping days.
    """
    maps = {k: dict(v) for k, v in all_series.items()}
    # Union of dates >= cutoff_date
    all_dates = sorted({d for v in all_series.values() for d, _ in v if d >= cutoff_date})
    if not all_dates:
        return [], {}

    # Find common start date where EVERY series has at least one observation <= date
    common_start = max(
        max(cutoff_date, v[0][0]) for v in all_series.values()
    )
    grid_dates = [d for d in all_dates if d >= common_start]
    if len(grid_dates) < 10:
        return [], {}

    # Seed each series with latest price <= common_start
    last_vals: Dict[str, float] = {}
    for k, v in all_series.items():
        seed = None
        for d, p in v:
            if d <= common_start:
                seed = p
            else:
                break
        if seed is None:
            seed = v[0][1]
        last_vals[k] = seed

    aligned: Dict[str, List[float]] = {k: [] for k in all_series}
    for d in grid_dates:
        for k, mp in maps.items():
            if d in mp:
                last_vals[k] = mp[d]
            aligned[k].append(last_vals[k])

    return grid_dates, aligned


def _daily_returns(prices: List[float]) -> List[float]:
    rets: List[float] = []
    for i in range(1, len(prices)):
        prev = prices[i - 1]
        rets.append((prices[i] / prev) - 1.0 if prev > 0 else 0.0)
    return rets


def _pearson(xs: List[float], ys: List[float]) -> Optional[float]:
    n = min(len(xs), len(ys))
    if n < 5:
        return None
    mx = sum(xs[:n]) / n
    my = sum(ys[:n]) / n
    num = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    dx = math.sqrt(sum((xs[i] - mx) ** 2 for i in range(n)))
    dy = math.sqrt(sum((ys[i] - my) ** 2 for i in range(n)))
    if dx <= 1e-12 or dy <= 1e-12:
        return None
    return max(-1.0, min(1.0, num / (dx * dy)))


def _compute_stats(
    prices: List[float],
    bench_prices: List[float],
    dates: List[str],
    initial_amount: float,
    risk_free_pct: float,
) -> Tuple[Dict[str, Any], List[float], List[float]]:
    start_p = prices[0]
    end_p = prices[-1]
    if start_p <= 0 or not math.isfinite(start_p) or not math.isfinite(end_p):
        raise ValueError("Invalid non-positive or non-finite price in backtest series.")
    curve = [initial_amount * (p / start_p) for p in prices]

    # Years spanned
    d0 = datetime.strptime(dates[0], "%Y-%m-%d")
    d1 = datetime.strptime(dates[-1], "%Y-%m-%d")
    years = max(0.05, (d1 - d0).days / 365.25)

    total_ret = ((end_p / start_p) - 1.0) * 100.0
    try:
        cagr = ((end_p / start_p) ** (1.0 / years) - 1.0) * 100.0
    except (OverflowError, ValueError, ZeroDivisionError):
        cagr = 0.0
    if not math.isfinite(cagr):
        cagr = 0.0

    rets = _daily_returns(prices)
    b_rets = _daily_returns(bench_prices)
    n = len(rets)
    mean_r = sum(rets) / n if n else 0.0
    var_r = sum((r - mean_r) ** 2 for r in rets) / max(1, n - 1) if n > 1 else 0.0
    vol_pct = math.sqrt(var_r) * math.sqrt(252.0) * 100.0

    sharpe = ((cagr - risk_free_pct) / vol_pct) if vol_pct > 0.05 else 0.0

    # Underwater drawdown curve (%)
    peak = curve[0]
    dd_curve: List[float] = []
    max_dd = 0.0
    for val in curve:
        if val > peak:
            peak = val
        dd = ((val / peak) - 1.0) * 100.0 if peak > 0 else 0.0
        dd_curve.append(dd)
        if abs(dd) > max_dd:
            max_dd = abs(dd)

    # Beta, Alpha, Correlation vs benchmark
    corr = _pearson(rets, b_rets)
    mb = sum(b_rets) / n if n else 0.0
    var_b = sum((b - mb) ** 2 for b in b_rets) / max(1, n - 1) if n > 1 else 0.0
    cov = sum((rets[i] - mean_r) * (b_rets[i] - mb) for i in range(n)) / max(1, n - 1) if n > 1 else 0.0
    beta = (cov / var_b) if var_b > 1e-12 else 0.0

    bench_cagr = ((bench_prices[-1] / bench_prices[0]) ** (1.0 / years) - 1.0) * 100.0
    alpha = cagr - (risk_free_pct + beta * (bench_cagr - risk_free_pct))

    return (
        {
            "final_value_inr": round(curve[-1], 0),
            "total_return_pct": round(total_ret, 2),
            "cagr_pct": round(cagr, 2),
            "volatility_pct": round(vol_pct, 2),
            "sharpe_ratio": round(sharpe, 2),
            "max_drawdown_pct": round(max_dd, 2),
            "beta": round(beta, 2),
            "alpha_pct": round(alpha, 2),
            "correlation_to_benchmark": round(corr, 2) if corr is not None else None,
        },
        curve,
        dd_curve,
    )


def _downsample_indices(length: int, max_points: int = 64) -> List[int]:
    if length <= max_points:
        return list(range(length))
    step = (length - 1) / (max_points - 1)
    idxs = sorted({int(round(i * step)) for i in range(max_points)})
    if idxs[-1] != length - 1:
        idxs.append(length - 1)
    return idxs


def run_backtest(
    db: FinMatchDB,
    opportunity_ids: List[str],
    benchmark_symbol: str = "NIFTYBEES.NS",
    period: str = "3y",
    initial_amount_inr: float = 100000.0,
    risk_free_rate_pct: float = 6.5,
) -> Dict[str, Any]:
    period = period if period in PERIOD_DAYS else "3y"
    init_amt = max(1000.0, float(initial_amount_inr))
    rf = max(0.0, min(15.0, float(risk_free_rate_pct)))
    bench_sym = (benchmark_symbol or "NIFTYBEES.NS").strip().upper()

    # Resolve unique instruments from DB (only live AMFI / Yahoo have historical series)
    targets: List[Tuple[str, str, str, str]] = []  # (key, symbol, data_source, name)
    skipped: List[str] = []
    seen_ids = set()
    for oid in opportunity_ids:
        key_up = str(oid).strip().upper()
        if not key_up or key_up in seen_ids:
            continue
        seen_ids.add(key_up)
        if len(targets) >= 4:
            break
        rec = db.get_opportunity(oid, include_meta=True)
        if not rec:
            skipped.append(f"{oid} (not found)")
            continue
        ds = rec.get("data_source", "")
        sym = rec.get("external_symbol")
        if ds in {"amfi_mfapi", "yahoo_finance"} and sym:
            targets.append((rec["opportunity_id"], str(sym), ds, rec["name"]))
        else:
            skipped.append(f"{oid} (no live time-series)")

    if not targets:
        raise ValueError("Select at least one live AMFI or Yahoo Finance instrument to backtest.")

    cutoff_dt = (datetime.now(timezone.utc) - timedelta(days=PERIOD_DAYS[period])).strftime("%Y-%m-%d")

    raw_series: Dict[str, List[Tuple[str, float]]] = {}
    display_names: Dict[str, str] = {}
    errors: List[str] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        futs = {
            pool.submit(fetch_historical_series, sym, ds, name): key
            for key, sym, ds, name in targets
        }
        bench_fut = pool.submit(fetch_historical_series, bench_sym, "yahoo_finance", None)

        for fut, key in futs.items():
            try:
                ser, nm = fut.result()
                raw_series[key] = ser
                display_names[key] = nm
            except Exception as exc:
                errors.append(f"{key}: {exc}")

        try:
            b_ser, b_name = bench_fut.result()
            raw_series["__BENCH__"] = b_ser
            display_names["__BENCH__"] = next(
                (b["label"] for b in BENCHMARKS if b["symbol"] == bench_sym),
                f"{b_name} ({bench_sym})",
            )
        except Exception as exc:
            raise ValueError(f"Could not fetch benchmark '{bench_sym}': {exc}")

    if len(raw_series) < 2:
        raise ValueError("Could not fetch historical prices for any selected instrument.")

    dates, aligned = _align_forward_fill(raw_series, cutoff_dt)
    if len(dates) < 10:
        raise ValueError("Insufficient overlapping trading days across selected instruments.")

    bench_prices = aligned["__BENCH__"]
    idxs = _downsample_indices(len(dates), max_points=64)
    sampled_dates = [dates[i] for i in idxs]

    metrics_list: List[Dict[str, Any]] = []
    growth_series: List[Dict[str, Any]] = []
    drawdown_series: List[Dict[str, Any]] = []
    daily_rets_map: Dict[str, List[float]] = {}

    inst_keys = [k for k in aligned if k != "__BENCH__"]
    for key in inst_keys:
        p = aligned[key]
        stats, curve, dd = _compute_stats(p, bench_prices, dates, init_amt, rf)
        metrics_list.append({"id": key, "name": display_names[key], "is_benchmark": False, **stats})
        growth_series.append({"id": key, "name": display_names[key], "is_benchmark": False, "values": [round(curve[i], 0) for i in idxs]})
        drawdown_series.append({"id": key, "name": display_names[key], "is_benchmark": False, "values": [round(dd[i], 2) for i in idxs]})
        daily_rets_map[key] = _daily_returns(p)

    # Equal-weight blended portfolio curve when >=2 instruments selected
    if len(inst_keys) >= 2:
        eq_norm = []
        for t in range(len(dates)):
            avg_growth = sum(aligned[k][t] / aligned[k][0] for k in inst_keys) / len(inst_keys)
            eq_norm.append(avg_growth * 100.0)
        stats, curve, dd = _compute_stats(eq_norm, bench_prices, dates, init_amt, rf)
        metrics_list.insert(
            0,
            {"id": "EQUAL-BLEND", "name": f"Equal-Weight Portfolio ({len(inst_keys)} assets)", "is_benchmark": False, "is_portfolio": True, **stats},
        )
        growth_series.insert(
            0,
            {"id": "EQUAL-BLEND", "name": "Equal-Weight Blend", "is_benchmark": False, "is_portfolio": True, "values": [round(curve[i], 0) for i in idxs]},
        )
        drawdown_series.insert(
            0,
            {"id": "EQUAL-BLEND", "name": "Equal-Weight Blend", "is_benchmark": False, "is_portfolio": True, "values": [round(dd[i], 2) for i in idxs]},
        )

    # Benchmark stats & series
    b_stats, b_curve, b_dd = _compute_stats(bench_prices, bench_prices, dates, init_amt, rf)
    b_stats["beta"] = 1.0
    b_stats["alpha_pct"] = 0.0
    b_stats["correlation_to_benchmark"] = 1.0
    metrics_list.append({"id": bench_sym, "name": display_names["__BENCH__"], "is_benchmark": True, **b_stats})
    growth_series.append({"id": bench_sym, "name": display_names["__BENCH__"], "is_benchmark": True, "values": [round(b_curve[i], 0) for i in idxs]})
    drawdown_series.append({"id": bench_sym, "name": display_names["__BENCH__"], "is_benchmark": True, "values": [round(b_dd[i], 2) for i in idxs]})

    # Pairwise correlation matrix across selected instruments
    corr_matrix: Dict[str, Any] = {"labels": [], "ids": [], "matrix": []}
    if len(inst_keys) >= 2:
        corr_matrix["ids"] = inst_keys
        corr_matrix["labels"] = [
            display_names[k]
            .split(" - ")[0]
            .replace("Nippon India ETF ", "")
            .replace("State Street ", "")
            .strip()[:22]
            for k in inst_keys
        ]
        for k1 in inst_keys:
            row = []
            for k2 in inst_keys:
                if k1 == k2:
                    row.append(1.0)
                else:
                    c = _pearson(daily_rets_map[k1], daily_rets_map[k2])
                    row.append(round(c, 2) if c is not None else 0.0)
            corr_matrix["matrix"].append(row)

    return {
        "period": period,
        "start_date": dates[0],
        "end_date": dates[-1],
        "trading_days": len(dates),
        "initial_amount_inr": init_amt,
        "benchmark_symbol": bench_sym,
        "benchmark_name": display_names["__BENCH__"],
        "risk_free_rate_pct": rf,
        "dates": sampled_dates,
        "metrics": metrics_list,
        "growth_series": growth_series,
        "drawdown_series": drawdown_series,
        "correlation_matrix": corr_matrix,
        "skipped": skipped + errors,
        "disclaimer": (
            "Backtest results are computed from real historical AMFI / Yahoo Finance data "
            "using forward-filled overlapping trading days. Past performance does NOT guarantee future results."
        ),
    }
