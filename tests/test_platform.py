"""
Integration & Unit Tests for Real-Time FinMatch AI v2.0.

Tests:
  - SQLite live-market schema, purge_legacy_mock_records, CRUD, feedback, saved queries
  - Real-time metric computation (CAGR, volatility, drawdown, risk tier, sparkline)
  - Document ingestion (.md, .csv, .json invalid rejection, real .pdf via pypdf)
  - Constrained portfolio allocation with live market-linked returns & guarantee guardrail
  - Risk profiler
  - End-to-end FastAPI endpoints (live sync disabled in isolated test DB except explicit smoke checks)
"""

from __future__ import annotations

import base64
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import uvicorn

from app.main import create_app
from src.auth import create_access_token, hash_password, verify_access_token, verify_password
from src.backtest import _align_forward_fill, _compute_stats, _pearson
from src.copilot import ask_copilot
from src.database import FinMatchDB, _DualRow, _translate_sql_for_pg
from src.fixed_income import get_fixed_income_comparison
from src.holdings import audit_holdings_csv
from src.ingest import ingest_content, ingest_pdf_base64
from src.live_data import _compute_metrics_from_series, classify_risk_from_volatility
from src.notifier import is_telegram_configured, notify_triggered_alerts, send_telegram_message
from src.planner import build_goal_plan
from src.portfolio import allocate_portfolio
from src.rebalance import compute_rebalance_plan, run_stress_test
from src.search_engine import BM25Index, FinMatchSearchEngine, compute_risk_profile, expand_semantic_tokens
from src.tax_overlap import analyze_portfolio_tax_and_overlap


def _make_minimal_pdf_bytes(text: str) -> bytes:
    """Generates a valid single-page text PDF in pure Python (no external writer lib)."""
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    lines = safe.splitlines()
    ops = ["BT", "/F1 11 Tf", "50 760 Td", "15 TL"]
    for i, line in enumerate(lines):
        if i == 0:
            ops.append(f"({line}) Tj")
        else:
            ops.append(f"T* ({line}) Tj")
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1", errors="replace")

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /MediaBox [0 0 612 792] /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream\nendobj\n",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(pdf))
        pdf.extend(obj)
    xref_pos = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        pdf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(pdf)


def _sample_live_records():
    return [
        {
            "opportunity_id": "MF-119091",
            "name": "HDFC Liquid Fund - Direct Plan - Growth",
            "provider": "HDFC",
            "category": "Liquid Fund",
            "minimum_investment_inr": 500,
            "tenure_min_months": 1.0,
            "tenure_max_months": 6.0,
            "risk": "Low",
            "expected_return_min_pct": 6.8,
            "expected_return_max_pct": 7.1,
            "return_type": "market-linked",
            "source_document": "mfapi.in/mf/119091",
            "extraction_confidence": 1.0,
            "market": "india_mf",
            "currency": "INR",
            "latest_price": 5120.45,
            "latest_price_inr": 5120.45,
            "price_date": "2026-12-18",
            "cagr_1y_pct": 6.95,
            "cagr_3y_pct": 7.1,
            "volatility_pct": 0.45,
            "max_drawdown_pct": 0.05,
            "sparkline": [4800, 4880, 4950, 5040, 5120],
            "external_symbol": "119091",
            "data_source": "amfi_mfapi",
        },
        {
            "opportunity_id": "MF-148958",
            "name": "Parag Parikh Conservative Hybrid Fund - Direct Growth",
            "provider": "PPFAS",
            "category": "Conservative Hybrid",
            "minimum_investment_inr": 1000,
            "tenure_min_months": 12.0,
            "tenure_max_months": 36.0,
            "risk": "Low to Moderate",
            "expected_return_min_pct": 9.2,
            "expected_return_max_pct": 11.4,
            "return_type": "market-linked",
            "source_document": "mfapi.in/mf/148958",
            "extraction_confidence": 1.0,
            "market": "india_mf",
            "currency": "INR",
            "latest_price": 16.42,
            "latest_price_inr": 16.42,
            "price_date": "2026-12-18",
            "cagr_1y_pct": 9.8,
            "cagr_3y_pct": 11.2,
            "volatility_pct": 4.9,
            "max_drawdown_pct": 2.3,
            "sparkline": [14.9, 15.3, 15.8, 16.1, 16.42],
            "external_symbol": "148958",
            "data_source": "amfi_mfapi",
        },
        {
            "opportunity_id": "Y-GOLDBEES_NS",
            "name": "Nippon India ETF Gold BeES",
            "provider": "Nippon India ETF",
            "category": "Gold ETF",
            "minimum_investment_inr": 103,
            "tenure_min_months": 12.0,
            "tenure_max_months": 60.0,
            "risk": "Moderate",
            "expected_return_min_pct": 14.0,
            "expected_return_max_pct": 16.5,
            "return_type": "market-linked",
            "source_document": "finance.yahoo.com/quote/GOLDBEES.NS",
            "extraction_confidence": 1.0,
            "market": "india_etf",
            "currency": "INR",
            "latest_price": 102.54,
            "latest_price_inr": 102.54,
            "price_date": "2026-12-18",
            "cagr_1y_pct": 15.2,
            "cagr_3y_pct": 16.0,
            "volatility_pct": 12.4,
            "max_drawdown_pct": 7.8,
            "sparkline": [89, 92, 95, 99, 102.54],
            "external_symbol": "GOLDBEES.NS",
            "data_source": "yahoo_finance",
        },
        {
            "opportunity_id": "Y-SPY",
            "name": "SPDR S&P 500 ETF Trust",
            "provider": "SPDR (US)",
            "category": "US Index ETF",
            "minimum_investment_inr": 67145,
            "tenure_min_months": 36.0,
            "tenure_max_months": 60.0,
            "risk": "Moderate-High",
            "expected_return_min_pct": 12.5,
            "expected_return_max_pct": 15.8,
            "return_type": "market-linked",
            "source_document": "finance.yahoo.com/quote/SPY",
            "extraction_confidence": 1.0,
            "market": "global_us",
            "currency": "USD",
            "latest_price": 727.39,
            "latest_price_inr": 67145.37,
            "price_date": "2026-12-18",
            "cagr_1y_pct": 14.1,
            "cagr_3y_pct": 15.3,
            "volatility_pct": 15.6,
            "max_drawdown_pct": 10.4,
            "sparkline": [640, 665, 680, 710, 727.39],
            "external_symbol": "SPY",
            "data_source": "yahoo_finance",
        },
    ]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_json(url: str, method: str = "GET", payload=None, extra_headers=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = dict(extra_headers or {})
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            ctype = resp.headers.get("Content-Type", "")
            body = json.loads(raw) if "application/json" in ctype else raw
            return resp.status, body
    except urllib.error.HTTPError as exc:
        with exc:
            raw = exc.read().decode("utf-8")
            code = exc.code
        try:
            body = json.loads(raw)
        except Exception:
            body = raw
        return code, body


class TestLiveMetricsAndIngestion(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db = FinMatchDB(db_path=Path(self.tmpdir.name) / "live.db")
        for rec in _sample_live_records():
            self.db.upsert_opportunity(rec, raw_text=rec["name"], source_format="live")

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_compute_metrics_from_series(self):
        start = datetime(2024, 1, 1)
        series = [(start + timedelta(days=i * 3), 100.0 * (1.001 ** i)) for i in range(180)]
        m = _compute_metrics_from_series(series)
        self.assertIsNotNone(m["cagr_1y_pct"])
        self.assertGreater(m["cagr_1y_pct"], 5.0)
        self.assertGreater(len(m["sparkline"]), 10)
        self.assertEqual(classify_risk_from_volatility(1.2), "Low")
        self.assertEqual(classify_risk_from_volatility(5.5), "Low to Moderate")
        self.assertEqual(classify_risk_from_volatility(11.0), "Moderate")
        self.assertEqual(classify_risk_from_volatility(18.0), "Moderate-High")
        self.assertEqual(classify_risk_from_volatility(28.0), "High")

    def test_pdf_factsheet_ingestion_via_pypdf(self):
        pdf_bytes = _make_minimal_pdf_bytes(
            "SBI Amrit Fixed Deposit\n"
            "Provider: State Bank of India\n"
            "Category: Bank Fixed Deposit\n"
            "Minimum Investment: Rs. 10000\n"
            "Tenure: 15 months\n"
            "Risk: Low\n"
            "Expected Return: 6.6% p.a.\n"
        )
        b64 = "data:application/pdf;base64," + base64.b64encode(pdf_bytes).decode("ascii")
        report = ingest_pdf_base64(b64, "sbi_fd.pdf", self.db)
        self.assertEqual(report["format"], "pdf")
        self.assertEqual(report["page_count"], 1)
        self.assertEqual(report["accepted_count"], 1)
        rec = report["accepted"][0]
        self.assertEqual(rec["provider"], "State Bank of India")
        self.assertEqual(rec["minimum_investment_inr"], 10000)
        self.assertEqual(rec["risk"], "Low")

    def test_bm25f_and_dynamic_search_with_market_filter(self):
        eng = FinMatchSearchEngine(self.db)
        res_all = eng.search("gold ETF", market="all")
        self.assertEqual(res_all["results"][0]["opportunity_id"], "Y-GOLDBEES_NS")

        res_us = eng.search("index ETF", market="global_us")
        self.assertTrue(all(r["market"] == "global_us" for r in res_us["results"]))

        idx = BM25Index(eng.opportunities)
        self.assertGreater(idx.score_by_id(["gold", "etf"], "Y-GOLDBEES_NS"), 0.0)

    def test_portfolio_allocation_live_rollup_and_guarantee_guardrail(self):
        eng = FinMatchSearchEngine(self.db)
        plan = allocate_portfolio(
            eng.opportunities,
            budget_inr=200000,
            risk_preference="Moderate",
            tenure_months=24,
            max_single_asset_pct=45.0,
            min_assets=3,
            max_assets=4,
        )
        self.assertEqual(plan["status"], "ok")
        self.assertIsNotNone(plan["summary"]["weighted_cagr_1y_pct"])
        self.assertIsNotNone(plan["summary"]["weighted_volatility_pct"])
        self.assertLessEqual(plan["summary"]["total_allocated_inr"], 200000)

        refused = allocate_portfolio(eng.opportunities, budget_inr=200000, requires_guarantee=True)
        self.assertTrue(refused["guardrail_triggered"])
        self.assertEqual(len(refused["allocations"]), 0)

    def test_invalid_json_rejected_and_feedback_saved(self):
        rep = ingest_content('{"opportunity_id":"BAD","minimum_investment_inr":-1}', "bad.json", self.db)
        self.assertEqual(rep["rejected_count"], 1)
        fb = self.db.add_feedback("Y-SPY", "index", 1, "Great")
        self.assertEqual(fb["rating"], 1)
        self.assertEqual(self.db.get_feedback_summary()["positive"], 1)

    def test_goal_planner_scenarios_and_inflation(self):
        plan = build_goal_plan(
            target_amount_inr=2500000,
            current_corpus_inr=300000,
            years=6,
            expected_return_pct=10.5,
            inflation_pct=6.0,
            adjust_for_inflation=True,
            goal_name="House Down Payment",
        )
        self.assertGreater(plan["inflation_adjusted_target_inr"], plan["nominal_target_inr"])
        s_con = plan["scenarios"]["conservative"]["required_monthly_sip_inr"]
        s_base = plan["scenarios"]["base"]["required_monthly_sip_inr"]
        s_opt = plan["scenarios"]["optimistic"]["required_monthly_sip_inr"]
        # Higher expected return lowers required monthly SIP
        self.assertGreater(s_con, s_base)
        self.assertGreater(s_base, s_opt)
        self.assertEqual(len(plan["yearly_projection"]), 7)

    def test_backtest_math_alignment_and_stats(self):
        d0 = datetime(2024, 1, 1)
        s1 = [((d0 + timedelta(days=i)).strftime("%Y-%m-%d"), 100.0 * (1.0005 ** i)) for i in range(0, 300, 2)]
        s2 = [((d0 + timedelta(days=i)).strftime("%Y-%m-%d"), 50.0 * (1.0003 ** i)) for i in range(0, 300, 3)]
        dates, aligned = _align_forward_fill({"A": s1, "B": s2}, "2024-01-01")
        self.assertGreater(len(dates), 50)
        stats, curve, dd = _compute_stats(aligned["A"], aligned["B"], dates, 100000.0, 6.5)
        self.assertGreater(stats["final_value_inr"], 100000.0)
        self.assertEqual(len(curve), len(dates))
        self.assertEqual(len(dd), len(dates))
        self.assertAlmostEqual(_pearson([1, 2, 3, 4, 5], [2, 4, 6, 8, 10]), 1.0, places=5)

    def test_watchlist_alerts_and_tax_overlap(self):
        wl = self.db.upsert_watchlist("Y-SPY", entry_price=650.0, units=2.0, note="Core US")
        self.assertEqual(wl["opportunity_id"], "Y-SPY")
        self.assertGreater(wl["pnl_pct"], 0)
        self.assertTrue(self.db.remove_watchlist("Y-SPY"))

        al = self.db.add_alert("Y-SPY", "price_above", 700.0, "Breakout")
        self.assertTrue(al["triggered"])
        al_low = self.db.add_alert("Y-SPY", "price_below", 600.0, "Buy dip")
        self.assertFalse(al_low["triggered"])
        self.assertTrue(self.db.delete_alert(al["id"]))
        self.assertTrue(self.db.delete_alert(al_low["id"]))

        tax = analyze_portfolio_tax_and_overlap(
            [
                {"opportunity_id": "MF-1", "name": "Axis ELSS Tax Saver", "provider": "Axis", "category": "ELSS Tax Saver", "market": "india_mf", "allocated_inr": 100000, "weight_pct": 50.0, "cagr_3y_pct": 12.0},
                {"opportunity_id": "MF-2", "name": "UTI Nifty 50 Index", "provider": "UTI", "category": "Index Fund", "market": "india_mf", "allocated_inr": 50000, "weight_pct": 25.0, "cagr_3y_pct": 11.0},
                {"opportunity_id": "MF-3", "name": "ICICI Nifty 50 Index", "provider": "ICICI", "category": "Index Fund", "market": "india_mf", "allocated_inr": 50000, "weight_pct": 25.0, "cagr_3y_pct": 11.0},
            ],
            holding_months=24,
            income_slab_pct=20.0,
        )
        titles = [w["title"] for w in tax["overlap_warnings"]]
        self.assertIn("Duplicate Nifty 50 Exposure", titles)
        self.assertIn("ELSS 3-Year Lock-In Conflict", titles)
        self.assertGreater(tax["summary"]["elss_80c_eligible_inr"], 0)
        self.assertEqual(tax["summary"]["estimated_tax_inr"], 0.0)  # under ₹1.25L equity LTCG exemption!

    def test_copilot_semantic_expansion_and_fixed_income(self):
        expanded = expand_semantic_tokens(["emergency", "ai"])
        self.assertIn("liquid", expanded)
        self.assertIn("nvda", expanded)

        eng = FinMatchSearchEngine(self.db)
        reply = ask_copilot(self.db, eng, "Where should I park safe emergency cash with guaranteed returns?")
        self.assertTrue(reply["guardrail_triggered"])
        self.assertGreaterEqual(len(reply["citations"]), 1)
        self.assertIn("not guaranteed", reply["reply"].lower() if "not guaranteed" in reply["reply"].lower() else "guaranteed")

        fi = get_fixed_income_comparison(self.db, income_slab_pct=30.0, amount_inr=100000.0)
        self.assertGreater(fi["count"], 5)
        self.assertTrue(any(r["is_live"] for r in fi["items"]))
        self.assertTrue(any(not r["is_live"] for r in fi["items"]))
        # Post-tax rate at 30% slab should be strictly less than pre-tax rate
        sample = fi["items"][0]
        self.assertLess(sample["post_tax_rate_pct"], sample["pre_tax_rate_pct"])

    def test_auth_password_hashing_and_token_tamper_resistance(self):
        pw_hash = hash_password("StrongPass123!")
        self.assertTrue(verify_password("StrongPass123!", pw_hash))
        self.assertFalse(verify_password("WrongPass!", pw_hash))

        secret = b"unit-test-secret-key-at-least-32-bytes"
        tok = create_access_token({"id": 7, "email": "a@example.com", "name": "Alice"}, secret)
        claims = verify_access_token(tok, secret)
        self.assertIsNotNone(claims)
        self.assertEqual(claims["sub"], "7")
        # Tampered token must fail
        self.assertIsNone(verify_access_token(tok[:-2] + "xx", secret))
        # Wrong secret must fail
        self.assertIsNone(verify_access_token(tok, b"wrong-secret-key-at-least-32-bytes!!"))

    def test_stress_test_rebalancer_and_holdings_audit(self):
        allocs = [
            {"opportunity_id": "Y-NIFTYBEES_NS", "name": "Nifty 50 BeES", "category": "Index ETF", "market": "india_etf", "allocated_inr": 60000},
            {"opportunity_id": "Y-GOLDBEES_NS", "name": "Gold BeES", "category": "Gold ETF", "market": "india_etf", "allocated_inr": 40000},
        ]
        st = run_stress_test(allocs)
        self.assertEqual(len(st["scenarios"]), 5)
        crash = next(s for s in st["scenarios"] if s["id"] == "equity_crash")
        self.assertLess(crash["portfolio_delta_inr"], 0)

        rb = compute_rebalance_plan(
            [
                {"name": "Equity", "current_value_inr": 80000, "target_weight_pct": 60},
                {"name": "Gold", "current_value_inr": 20000, "target_weight_pct": 40},
            ],
            new_cash_inr=0,
            drift_threshold_pct=3.0,
        )
        actions = {t["name"]: t["action"] for t in rb["trades"]}
        self.assertEqual(actions["Equity"], "SELL")
        self.assertEqual(actions["Gold"], "BUY")

        csv_sample = (
            "name,category,invested_inr,current_value_inr,holding_months\n"
            "Flexi Cap,Flexi Cap Equity,100000,130000,9\n"
            "IT ETF,Sector ETF,80000,65000,14\n"
        )
        audit = audit_holdings_csv(csv_sample, income_slab_pct=20.0)
        self.assertEqual(audit["summary"]["harvest_opportunities"], 1)
        self.assertEqual(audit["summary"]["ltcg_wait_count"], 1)

    def test_saved_goals_crud_and_notifier_noop_when_unset(self):
        import os
        from unittest import mock

        g = self.db.save_goal(
            goal_name="Retirement",
            target_amount_inr=5000000.0,
            current_corpus_inr=500000.0,
            years=10,
            expected_return_pct=11.0,
            inflation_pct=6.0,
            adjust_for_inflation=True,
            required_monthly_sip_inr=38500.0,
            user_id="user-1",
        )
        self.assertEqual(g["goal_name"], "Retirement")
        self.assertGreater(g["effective_target_inr"], g["target_amount_inr"])
        self.assertGreater(g["progress_pct"], 0.0)
        self.assertEqual(len(self.db.list_goals(user_id="user-1")), 1)
        self.assertEqual(len(self.db.list_goals(user_id="guest")), 0)
        self.assertTrue(self.db.delete_goal(g["id"], user_id="user-1"))
        self.assertEqual(len(self.db.list_goals(user_id="user-1")), 0)

        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": ""}):
            self.assertFalse(is_telegram_configured())
            res = send_telegram_message("test")
            self.assertFalse(res["sent"])
            nres = notify_triggered_alerts([{"triggered": True, "name": "Test", "condition": "price_above", "threshold": 100, "current_value": 105}])
            self.assertFalse(nres["sent"])
            self.assertEqual(nres["triggered_count"], 1)

        # Ensure HTML special chars (e.g. "S&P 500 <ETF>") are escaped for Telegram HTML parse_mode
        captured = {}

        def _fake_send(msg):
            captured["text"] = msg
            return {"sent": True}

        with (
            mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "tok", "TELEGRAM_CHAT_ID": "123"}),
            mock.patch("src.notifier.send_telegram_message", side_effect=_fake_send),
        ):
            r = notify_triggered_alerts([{"triggered": True, "name": "S&P 500 <ETF>", "condition": "price_above", "threshold": 500, "current_value": 510}])
            self.assertTrue(r["sent"])
            self.assertIn("S&amp;P 500 &lt;ETF&gt;", captured["text"])
            self.assertNotIn("<ETF>", captured["text"])


class TestLiveFastAPIEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.app = create_app(db_path=Path(cls.tmpdir.name) / "api.db", auto_sync_if_empty=False)
        for rec in _sample_live_records():
            cls.app.state.db.upsert_opportunity(rec, raw_text=rec["name"], source_format="live")
        cls.app.state.db.set_meta("usd_inr_rate", 92.31)
        cls.app.state.engine.reload()

        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        config = uvicorn.Config(cls.app, host="127.0.0.1", port=cls.port, log_level="error")
        cls.server = uvicorn.Server(config)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(40):
            try:
                s, _ = _http_json(f"{cls.base}/api/health")
                if s == 200:
                    break
            except Exception:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(timeout=5)
        cls.tmpdir.cleanup()

    def test_health_search_guardrail_analytics_pdf(self):
        s, h = _http_json(f"{self.base}/api/health")
        self.assertEqual(s, 200)
        self.assertEqual(h["mode"], "real-time-live")
        self.assertEqual(h["catalog_size"], 4)

        s, html = _http_json(f"{self.base}/")
        self.assertEqual(s, 200)
        self.assertIn("FinMatch AI", html)

        s, q = _http_json(f"{self.base}/api/query", "POST", {"query": "I have ₹50,000 low risk liquid fund"})
        self.assertEqual(s, 200)
        self.assertGreaterEqual(len(q["results"]), 1)
        self.assertEqual(q["results"][0]["opportunity_id"], "MF-119091")

        s, g = _http_json(f"{self.base}/api/query", "POST", {"query": "guaranteed 15% return from HDFC"})
        self.assertEqual(s, 200)
        self.assertTrue(g["guardrail_triggered"])
        self.assertEqual(len(g["results"]), 0)

        s, an = _http_json(f"{self.base}/api/analytics")
        self.assertEqual(s, 200)
        self.assertEqual(an["usd_inr_rate"], 92.31)
        self.assertGreaterEqual(len(an["risk_return_scatter"]), 4)

        pdf_bytes = _make_minimal_pdf_bytes(
            "ICICI Bank FD\nProvider: ICICI Bank\nCategory: Bank Fixed Deposit\n"
            "Minimum Investment: Rs. 25000\nTenure: 12 months\nRisk: Low\nExpected Return: 6.7% p.a.\n"
        )
        s, ing = _http_json(
            f"{self.base}/api/ingest/pdf",
            "POST",
            {"filename": "icici.pdf", "content_base64": base64.b64encode(pdf_bytes).decode("ascii")},
        )
        self.assertEqual(s, 200)
        self.assertEqual(ing["accepted_count"], 1)
        new_id = ing["accepted"][0]["opportunity_id"]
        s_del, _ = _http_json(f"{self.base}/api/opportunities/{new_id}", "DELETE")
        self.assertEqual(s_del, 200)

        # Risk profiler
        s, rp = _http_json(f"{self.base}/api/risk-profile", "POST", {"horizon": 5, "loss_tolerance": 5, "experience": 4, "income_stability": 5, "return_goal": 5, "budget_inr": 100000})
        self.assertEqual(s, 200)
        self.assertEqual(rp["risk_preference"], "High")

    def test_auth_per_user_isolation_and_metrics(self):
        # Register User A
        s, reg = _http_json(
            f"{self.base}/api/auth/register",
            "POST",
            {"name": "Alice Investor", "email": "alice@test.com", "password": "Password123!"},
        )
        self.assertEqual(s, 200)
        tok = reg["token"]
        auth_h = {"Authorization": f"Bearer {tok}"}

        # Duplicate email rejected with 409
        s_dup, _ = _http_json(
            f"{self.base}/api/auth/register",
            "POST",
            {"name": "Alice Dup", "email": "alice@test.com", "password": "Password123!"},
        )
        self.assertEqual(s_dup, 409)

        # Bad password returns 401
        s_bad, _ = _http_json(
            f"{self.base}/api/auth/login",
            "POST",
            {"email": "alice@test.com", "password": "WrongPassword!"},
        )
        self.assertEqual(s_bad, 401)

        # /api/auth/me validates token
        s_me, me = _http_json(f"{self.base}/api/auth/me", extra_headers=auth_h)
        self.assertEqual(s_me, 200)
        self.assertTrue(me["authenticated"])
        self.assertEqual(me["user"]["email"], "alice@test.com")

        # User A pins Y-SPY; guest must NOT see it (strict isolation!)
        s_add, _ = _http_json(
            f"{self.base}/api/watchlist",
            "POST",
            {"opportunity_id": "Y-SPY", "entry_price": 700.0, "units": 1},
            extra_headers=auth_h,
        )
        self.assertEqual(s_add, 200)
        _, wl_user = _http_json(f"{self.base}/api/watchlist", extra_headers=auth_h)
        _, wl_guest = _http_json(f"{self.base}/api/watchlist")
        self.assertEqual(wl_user["count"], 1)
        self.assertEqual(wl_guest["count"], 0)

        # User A saves a goal; guest must NOT see it (strict isolation!)
        s_g_add, g_created = _http_json(
            f"{self.base}/api/goals",
            "POST",
            {
                "goal_name": "Child Education",
                "target_amount_inr": 2500000,
                "current_corpus_inr": 200000,
                "years": 8,
                "expected_return_pct": 10.5,
                "inflation_pct": 6.0,
                "adjust_for_inflation": True,
            },
            extra_headers=auth_h,
        )
        self.assertEqual(s_g_add, 200)
        self.assertTrue(g_created["saved"])
        gid = g_created["item"]["id"]
        _, g_user = _http_json(f"{self.base}/api/goals", extra_headers=auth_h)
        _, g_guest = _http_json(f"{self.base}/api/goals")
        self.assertEqual(g_user["count"], 1)
        self.assertEqual(g_guest["count"], 0)
        s_g_del, _ = _http_json(f"{self.base}/api/goals/{gid}", "DELETE", extra_headers=auth_h)
        self.assertEqual(s_g_del, 200)

        # Telegram test endpoint should gracefully report unconfigured (or sent) without 500
        s_tg, tg = _http_json(f"{self.base}/api/alerts/test-telegram", "POST")
        self.assertEqual(s_tg, 200)
        self.assertIn("configured", tg)

        # Malformed quantitative payloads must return 400, never 500
        for ep, bad in (
            ("/api/portfolio/rebalance", {"holdings": [{"name": "A", "current_value_inr": "abc", "target_weight_pct": 100}]}),
            ("/api/portfolio/stress-test", {"allocations": [{"name": "A", "allocated_inr": "abc"}]}),
            ("/api/portfolio/tax-estimate", {"allocations": [{"name": "A", "allocated_inr": "abc"}]}),
        ):
            s_bad_p, _ = _http_json(f"{self.base}{ep}", "POST", bad)
            self.assertEqual(s_bad_p, 400, f"{ep} should return 400 on bad payload")

        # Registered user ID listing works for background alert dispatch
        self.assertGreaterEqual(len(self.app.state.db.list_user_ids()), 1)

    def test_hardcore_boundary_and_concurrency_guards(self):
        # 1. Non-finite prices (NaN / Inf) must be dropped cleanly
        start = datetime(2025, 1, 1)
        dirty_series = [(start + timedelta(days=i), float("inf") if i == 5 else float("nan") if i == 8 else 100.0 + i) for i in range(40)]
        m = _compute_metrics_from_series(dirty_series)
        self.assertIsNotNone(m["latest_price"])
        self.assertTrue(all(x == x and abs(x) < 1e9 for x in m["sparkline"]))

        # 1b. 5Y CAGR computes accurately on 6-year series
        s6 = [(datetime(2020, 1, 1) + timedelta(days=i * 7), 100.0 * (1.12 ** ((i * 7) / 365.25))) for i in range(320)]
        m6 = _compute_metrics_from_series(s6)
        self.assertIsNotNone(m6["cagr_5y_pct"])
        self.assertAlmostEqual(m6["cagr_5y_pct"], 12.0, delta=0.5)

        # 2. Goal planner scenario ordering holds even at minimum 1% return
        low_plan = build_goal_plan(target_amount_inr=100000, years=5, expected_return_pct=1.0, adjust_for_inflation=False)
        self.assertLessEqual(low_plan["scenarios"]["conservative"]["annual_return_pct"], low_plan["scenarios"]["base"]["annual_return_pct"])
        self.assertLessEqual(low_plan["scenarios"]["base"]["annual_return_pct"], low_plan["scenarios"]["optimistic"]["annual_return_pct"])

        # 3. Backtest stats reject zero starting price cleanly
        with self.assertRaises(ValueError):
            _compute_stats([0.0, 10.0, 12.0], [100.0, 101.0, 102.0], ["2025-01-01", "2025-01-02", "2025-01-03"], 100000.0, 6.5)

        # 4. Concurrent reload + search must not raise under RLock
        errors = []
        eng = self.app.state.engine

        def _reloader():
            try:
                for _ in range(10):
                    eng.reload()
            except Exception as exc:
                errors.append(exc)

        def _searcher():
            try:
                for _ in range(10):
                    eng.search("liquid gold", log_to_db=False)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_reloader), threading.Thread(target=_searcher), threading.Thread(target=_searcher)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.assertEqual(errors, [])

        # 5. Postgres SQL translation layer
        pg_ddl = _translate_sql_for_pg("CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, x TEXT); SELECT * FROM t WHERE id = ?")
        self.assertIn("SERIAL PRIMARY KEY", pg_ddl)
        self.assertIn("%s", pg_ddl)
        self.assertNotIn("?", pg_ddl)
        pg_glob = _translate_sql_for_pg("DELETE FROM opportunities WHERE opportunity_id GLOB 'OPP[0-9][0-9][0-9]'")
        self.assertIn("~ '^OPP[0-9]{3}$'", pg_glob)
        dr = _DualRow({"cnt": 42, "name": "ok"})
        self.assertEqual(dr[0], 42)
        self.assertEqual(dr["cnt"], 42)

    def test_common_indian_mf_investor_query_parser_fixes(self):
        from src.query_parser import parse_financial_query

        # "5000 monthly SIP" must NOT parse tenure as 5000 months
        p1 = parse_financial_query("I want to start a ₹5000 monthly SIP in a safe fund")
        self.assertEqual(p1.budget_inr, 5000)
        self.assertIsNone(p1.tenure_min_months)

        # Shorthand "50k" and "1.5 cr" budgets must parse
        p2 = parse_financial_query("I have 50k to invest for 5 years")
        self.assertEqual(p2.budget_inr, 50000)
        p3 = parse_financial_query("Goal of 1.5 cr retirement")
        self.assertEqual(p3.budget_inr, 15000000)

        # "low ticket size" must NOT parse risk=Low
        p4 = parse_financial_query("Best Nifty 50 index fund with low ticket size")
        self.assertIsNone(p4.risk_preference)

        # "SBI Contra Fund" must NOT flag "Contra Fund" as unknown provider
        p5 = parse_financial_query("SBI Contra Fund")
        self.assertTrue(p5.is_provider_known)
        self.assertIsNone(p5.provider)

        # Ranker must not divide by zero on budget=0 or target_ret=0
        from src.ranker import OpportunityRanker
        rk = OpportunityRanker()
        s, *_ = rk.score_opportunity(
            _sample_live_records()[0],
            {"budget_inr": 0, "desired_return_pct": 0.0, "free_text_terms": []},
        )
        self.assertIsInstance(s, float)

        # Check /api/metrics + security headers
        req = urllib.request.Request(f"{self.base}/api/metrics")
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
            m = json.loads(resp.read().decode("utf-8"))
            self.assertGreaterEqual(m["registered_users"], 1)


if __name__ == "__main__":
    unittest.main()
