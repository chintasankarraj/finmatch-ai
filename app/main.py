"""
FinMatch AI — Production-Ready Real-Time Wealth Discovery & Portfolio Engine.

Powered by live public market feeds:
  - India Mutual Funds : AMFI public API (api.mfapi.in)
  - India & Global ETFs / Stocks : Yahoo Finance v8 Chart API
  - Real PDF / Factsheet Upload : pypdf extraction + schema validation
  - Optional Gemini 2.0 Flash Copilot + Grounded Offline Fallback
  - PBKDF2 + HMAC-SHA256 optional user accounts with per-user Watchlist/Alerts/Saved
  - Background live-sync daemon, security headers, and sliding-window rate limiting
"""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Deque, Dict, Optional, Tuple

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.schemas import (
    AddMfRequest,
    AddTickerRequest,
    AlertRequest,
    BacktestRequest,
    CompareRequest,
    CopilotRequest,
    FeedbackRequest,
    GoalPlanRequest,
    HoldingsAuditRequest,
    IngestRequest,
    LoginRequest,
    PdfIngestRequest,
    PortfolioRequest,
    QueryRequest,
    RebalanceRequest,
    RegisterRequest,
    RiskProfileRequest,
    SaveQueryRequest,
    StressTestRequest,
    TaxEstimateRequest,
    WatchlistRequest,
)
from src.auth import (
    create_access_token,
    hash_password,
    load_secret_key,
    validate_registration,
    verify_access_token,
    verify_password,
)
from src.backtest import BENCHMARKS, run_backtest
from src.copilot import ask_copilot
from src.database import FinMatchDB
from src.fixed_income import get_fixed_income_comparison
from src.holdings import audit_holdings_csv
from src.ingest import ingest_content, ingest_pdf_base64
from src.live_data import (
    fetch_amfi_scheme,
    fetch_usd_inr_rate,
    fetch_yahoo_instrument,
    search_amfi_schemes,
    sync_live_catalog,
)
from src.news import fetch_instrument_news
from src.notifier import is_telegram_configured, notify_triggered_alerts, send_telegram_message
from src.planner import build_goal_plan
from src.portfolio import allocate_portfolio
from src.ranker import DEFAULT_WEIGHTS
from src.rebalance import compute_rebalance_plan, run_stress_test
from src.search_engine import FinMatchSearchEngine, compute_risk_profile
from src.tax_overlap import analyze_portfolio_tax_and_overlap

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Sliding-window rate limits: (path_prefix, max_requests, window_seconds)
RATE_LIMITS: Tuple[Tuple[str, int, int], ...] = (
    ("/api/auth/", 20, 60),
    ("/api/live/sync", 6, 60),
    ("/api/copilot/chat", 30, 60),
    ("/api/ingest", 20, 60),
)


def _resolve_user_id(request: Request, secret_key: bytes) -> str:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        claims = verify_access_token(token, secret_key)
        if claims and claims.get("sub"):
            return str(claims["sub"])
    return "guest"


def _resolve_user_claims(request: Request, secret_key: bytes) -> Optional[Dict[str, Any]]:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return verify_access_token(auth_header[7:].strip(), secret_key)
    return None


def create_app(
    db_path: Optional[str | Path] = None,
    auto_sync_if_empty: bool = True,
    enable_background_sync: Optional[bool] = None,
) -> FastAPI:
    started_at = time.time()
    app = FastAPI(
        title="FinMatch AI — Real-Time Wealth Discovery & Portfolio Engine",
        description=(
            "Live financial screening, hybrid semantic + BM25F + TF-IDF ranking, constrained portfolio "
            "allocation, historical backtesting, goal planning, PDF factsheet parsing, grounded AI Copilot, "
            "and optional user accounts."
        ),
        version="3.0.0",
    )

    cors_env = os.getenv("FINMATCH_CORS_ORIGINS", "").strip()
    cors_origins = [o.strip() for o in cors_env.split(",") if o.strip()] if cors_env else ["*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=bool(cors_env and "*" not in cors_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Security Headers + Sliding-Window Rate Limiting Middleware
    buckets: Dict[Tuple[str, str], Deque[float]] = defaultdict(deque)
    rl_lock = threading.Lock()

    @app.middleware("http")
    async def security_and_rate_limit(request: Request, call_next):
        path = request.url.path
        xff = request.headers.get("X-Forwarded-For", "").strip()
        client_ip = (
            xff.split(",")[0].strip()
            if xff
            else (request.client.host if request.client else "unknown")
        )

        for prefix, max_req, window in RATE_LIMITS:
            if path.startswith(prefix):
                now = time.time()
                key = (client_ip, prefix)
                with rl_lock:
                    dq = buckets[key]
                    while dq and (now - dq[0]) > window:
                        dq.popleft()
                    if len(dq) >= max_req:
                        return JSONResponse(
                            status_code=429,
                            content={"detail": f"Rate limit exceeded ({max_req} req / {window}s). Please slow down."},
                        )
                    dq.append(now)
                    # Periodically prune idle IP buckets to prevent unbounded memory growth
                    if len(buckets) > 512:
                        stale = [k for k, q in buckets.items() if not q or (now - q[-1]) > 120]
                        for k in stale:
                            buckets.pop(k, None)
                break

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response

    effective_db_path = db_path or os.getenv("FINMATCH_DB_PATH") or None
    db = (
        FinMatchDB(db_path=effective_db_path, database_url="" if db_path is not None else None)
        if effective_db_path
        else FinMatchDB()
    )
    secret_key = load_secret_key(
        secret_file=(Path(effective_db_path).parent / ".secret_key") if effective_db_path else None
    )

    db.purge_legacy_mock_records()
    needs_initial_sync = bool(auto_sync_if_empty and not db.list_opportunities(include_meta=False))

    engine = FinMatchSearchEngine(db)
    app.state.db = db
    app.state.engine = engine
    app.state.secret_key = secret_key

    # Non-blocking initial sync so cloud health checks pass immediately on cold start
    if needs_initial_sync:
        def _initial_sync() -> None:
            try:
                sync_live_catalog(db, purge_mock=True)
                engine.reload()
            except Exception as exc:
                print(f"[FinMatch AI] Initial live sync warning: {exc}")

        threading.Thread(target=_initial_sync, daemon=True, name="finmatch-initial-sync").start()

    # Optional scheduled background refresh daemon
    auto_sync_hours = float(os.getenv("FINMATCH_AUTO_SYNC_HOURS", "6") or "6")
    should_bg_sync = (
        enable_background_sync
        if enable_background_sync is not None
        else (auto_sync_hours > 0 and auto_sync_if_empty)
    )
    if should_bg_sync:
        def _bg_sync_loop() -> None:
            interval = max(600.0, auto_sync_hours * 3600.0)
            while True:
                time.sleep(interval)
                try:
                    sync_live_catalog(db, purge_mock=True)
                    engine.reload()
                    all_alerts = []
                    for uid in ["guest", *db.list_user_ids()]:
                        all_alerts.extend(db.list_alerts(user_id=uid))
                    notify_triggered_alerts(all_alerts)
                except Exception as exc:
                    print(f"[FinMatch AI] Background sync error: {exc}")

        threading.Thread(target=_bg_sync_loop, daemon=True, name="finmatch-live-sync").start()

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_index():
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            return JSONResponse({"message": "Frontend not built yet."})
        return FileResponse(str(index_file))

    # ------------------------------------------------------------------
    # Health, Metrics & Live Status
    # ------------------------------------------------------------------
    @app.get("/api/health")
    def health(request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        alerts = db.list_alerts(user_id=uid)
        triggered_cnt = sum(1 for a in alerts if a["triggered"])
        return {
            "status": "ok",
            "version": "3.0.0",
            "mode": "real-time-live",
            "db_backend": "postgres" if db._is_pg else "sqlite",
            "catalog_size": len(engine.opportunities),
            "providers": len(engine.known_providers),
            "categories": len(engine.known_categories),
            "usd_inr_rate": db.get_meta("usd_inr_rate"),
            "last_synced_at": db.get_meta("last_live_sync"),
            "auto_sync_hours": auto_sync_hours if should_bg_sync else 0,
            "watchlist_count": len(db.list_watchlist(user_id=uid)),
            "triggered_alerts_count": triggered_cnt,
            "authenticated": uid != "guest",
            "default_weights": DEFAULT_WEIGHTS,
        }

    @app.get("/api/metrics")
    def metrics() -> Dict[str, Any]:
        an = db.get_analytics()
        db_size_kb = round(db.db_path.stat().st_size / 1024.0, 1) if db.db_path.exists() else 0.0
        return {
            "version": "3.0.0",
            "db_backend": "postgres" if db._is_pg else "sqlite",
            "uptime_seconds": round(time.time() - started_at, 1),
            "db_size_kb": db_size_kb,
            "registered_users": db.count_users(),
            "catalog_size": an["total_opportunities"],
            "queries_total": an["queries"]["total"],
            "guardrail_triggers": an["queries"]["guardrail_triggered"],
            "avg_latency_ms": an["queries"]["avg_latency_ms"],
            "auto_sync_enabled": bool(should_bg_sync),
            "auto_sync_hours": auto_sync_hours if should_bg_sync else 0,
            "gemini_configured": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        }

    # ------------------------------------------------------------------
    # Authentication (Optional Sign-In; Guest Mode Works Out-of-the-Box)
    # ------------------------------------------------------------------
    @app.post("/api/auth/register")
    def auth_register(req: RegisterRequest) -> Dict[str, Any]:
        err = validate_registration(req.name, req.email, req.password)
        if err:
            raise HTTPException(status_code=400, detail=err)
        try:
            pw_hash = hash_password(req.password)
            user = db.create_user(req.name, req.email, pw_hash)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        token = create_access_token(user, secret_key)
        return {"token": token, "user": user}

    @app.post("/api/auth/login")
    def auth_login(req: LoginRequest) -> Dict[str, Any]:
        row = db.get_user_by_email(req.email)
        if not row or not verify_password(req.password, row["password_hash"]):
            raise HTTPException(status_code=401, detail="Invalid email or password.")
        user = {"id": row["id"], "name": row["name"], "email": row["email"], "created_at": row["created_at"]}
        token = create_access_token(user, secret_key)
        return {"token": token, "user": user}

    @app.get("/api/auth/me")
    def auth_me(request: Request) -> Dict[str, Any]:
        claims = _resolve_user_claims(request, secret_key)
        if not claims:
            return {"authenticated": False, "user": None}
        user = db.get_user_by_id(int(claims["sub"]))
        if not user:
            return {"authenticated": False, "user": None}
        return {"authenticated": True, "user": user}

    # ------------------------------------------------------------------
    # Live Market Data Sync & On-Demand Lookup
    # ------------------------------------------------------------------
    @app.post("/api/live/sync")
    def live_sync() -> Dict[str, Any]:
        res = sync_live_catalog(db, purge_mock=True)
        engine.reload()
        res["catalog_size"] = len(engine.opportunities)
        return res

    @app.get("/api/live/search-mf")
    def live_search_mf(q: str = Query(..., min_length=2, max_length=100)) -> Dict[str, Any]:
        try:
            items = search_amfi_schemes(q, limit=15)
            return {"query": q, "count": len(items), "items": items}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"AMFI search error: {exc}")

    @app.post("/api/live/add-mf")
    def live_add_mf(req: AddMfRequest) -> Dict[str, Any]:
        try:
            rec = fetch_amfi_scheme(req.scheme_code, min_inv_inr=req.min_investment_inr)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not fetch AMFI scheme {req.scheme_code}: {exc}")
        db.upsert_opportunity(rec, raw_text=rec["raw_text"], source_format="amfi_api", is_core=False)
        engine.reload()
        return {"added": True, "instrument": rec, "catalog_size": len(engine.opportunities)}

    @app.post("/api/live/add-ticker")
    def live_add_ticker(req: AddTickerRequest) -> Dict[str, Any]:
        sym = req.symbol.strip().upper()
        fx_rate = db.get_meta("usd_inr_rate")
        if not fx_rate:
            fx_rate, _ = fetch_usd_inr_rate()
            db.set_meta("usd_inr_rate", fx_rate)
        try:
            rec = fetch_yahoo_instrument(sym, fx_usd_inr=float(fx_rate))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not fetch ticker '{sym}': {exc}")
        db.upsert_opportunity(rec, raw_text=rec["raw_text"], source_format="yahoo_api", is_core=False)
        engine.reload()
        return {"added": True, "instrument": rec, "catalog_size": len(engine.opportunities)}

    # ------------------------------------------------------------------
    # Opportunities Catalog
    # ------------------------------------------------------------------
    @app.get("/api/opportunities")
    def list_opportunities(
        risk: Optional[str] = Query(default=None),
        category: Optional[str] = Query(default=None),
        provider: Optional[str] = Query(default=None),
        return_type: Optional[str] = Query(default=None),
        market: Optional[str] = Query(default=None),
        max_budget: Optional[float] = Query(default=None),
        search: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        items = db.list_opportunities(
            include_meta=True,
            risk=risk,
            category=category,
            provider=provider,
            return_type=return_type,
            market=market if market and market != "all" else None,
            max_budget=max_budget,
            search=search,
        )
        return {
            "count": len(items),
            "items": items,
            "usd_inr_rate": db.get_meta("usd_inr_rate"),
            "last_synced_at": db.get_meta("last_live_sync"),
            "vocabulary": {
                "providers": engine.known_providers,
                "categories": engine.known_categories,
                "risk_levels": ["Low", "Low to Moderate", "Moderate", "Moderate-High", "High"],
                "markets": [
                    {"id": "india_mf", "label": "India Mutual Funds"},
                    {"id": "india_etf", "label": "India ETFs & Stocks"},
                    {"id": "global_us", "label": "Global / US Market"},
                    {"id": "uploaded", "label": "Uploaded Factsheets"},
                ],
            },
        }

    @app.get("/api/opportunities/{opp_id}")
    def get_opportunity(opp_id: str) -> Dict[str, Any]:
        item = db.get_opportunity(opp_id, include_meta=True)
        if not item:
            raise HTTPException(status_code=404, detail=f"Instrument '{opp_id}' not found.")
        return item

    @app.delete("/api/opportunities/{opp_id}")
    def delete_opportunity(opp_id: str) -> Dict[str, Any]:
        ok, msg = db.delete_opportunity(opp_id, allow_core=True)
        if not ok:
            raise HTTPException(status_code=404, detail=msg)
        engine.reload()
        return {"deleted": True, "message": msg, "catalog_size": len(engine.opportunities)}

    # ------------------------------------------------------------------
    # Search & Recommendation
    # ------------------------------------------------------------------
    @app.post("/api/query")
    def run_query(req: QueryRequest) -> Dict[str, Any]:
        overrides_dict = req.overrides.model_dump(exclude_unset=True) if req.overrides else None
        return engine.search(
            query=req.query,
            top_k=req.top_k,
            mode=req.mode,
            weights=req.weights,
            overrides=overrides_dict,
            budget_stretch_factor=req.budget_stretch_factor,
            market=req.market,
            log_to_db=True,
        )

    # ------------------------------------------------------------------
    # Side-by-Side Comparison
    # ------------------------------------------------------------------
    @app.post("/api/compare")
    def compare_opportunities(req: CompareRequest) -> Dict[str, Any]:
        data = engine.compare(req.opportunity_ids)
        if not data["opportunities"]:
            raise HTTPException(status_code=404, detail="No matching instruments found.")
        return data

    # ------------------------------------------------------------------
    # Portfolio Allocation Optimizer
    # ------------------------------------------------------------------
    @app.post("/api/portfolio/allocate")
    def portfolio_allocate(req: PortfolioRequest) -> Dict[str, Any]:
        pool = engine.opportunities
        if req.market and req.market != "all":
            pool = [o for o in pool if o.get("market") == req.market]
        return allocate_portfolio(
            opportunities=pool,
            budget_inr=req.budget_inr,
            risk_preference=req.risk_preference,
            tenure_months=req.tenure_months,
            max_single_asset_pct=req.max_single_asset_pct,
            min_assets=req.min_assets,
            max_assets=req.max_assets,
            requires_guarantee=req.requires_guarantee,
        )

    # ------------------------------------------------------------------
    # Document & PDF Factsheet Ingestion
    # ------------------------------------------------------------------
    @app.post("/api/ingest")
    def ingest_document(req: IngestRequest) -> Dict[str, Any]:
        report = ingest_content(content=req.content, filename=req.filename, db=db)
        if report["accepted_count"] > 0:
            engine.reload()
        report["catalog_size"] = len(engine.opportunities)
        return report

    @app.post("/api/ingest/pdf")
    def ingest_pdf(req: PdfIngestRequest) -> Dict[str, Any]:
        report = ingest_pdf_base64(
            content_base64=req.content_base64,
            filename=req.filename,
            db=db,
        )
        if report["accepted_count"] > 0:
            engine.reload()
        report["catalog_size"] = len(engine.opportunities)
        return report

    # ------------------------------------------------------------------
    # Grounded AI Advisor Copilot & Fixed Income / T-Bill Reference
    # ------------------------------------------------------------------
    @app.post("/api/copilot/chat")
    def copilot_chat(req: CopilotRequest) -> Dict[str, Any]:
        return ask_copilot(db=db, engine=engine, message=req.message, history=req.history)

    @app.get("/api/fixed-income")
    def fixed_income(
        slab_pct: float = Query(default=20.0, ge=0.0, le=42.0),
        amount_inr: float = Query(default=100000.0, ge=1000.0),
    ) -> Dict[str, Any]:
        return get_fixed_income_comparison(db=db, income_slab_pct=slab_pct, amount_inr=amount_inr)

    # ------------------------------------------------------------------
    # Portfolio Overlap, India Tax, Stress Test & Rebalancer (Zero-Token)
    # ------------------------------------------------------------------
    @app.post("/api/portfolio/tax-estimate")
    def portfolio_tax_estimate(req: TaxEstimateRequest) -> Dict[str, Any]:
        try:
            return analyze_portfolio_tax_and_overlap(
                allocations=req.allocations,
                holding_months=req.holding_months,
                income_slab_pct=req.income_slab_pct,
            )
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid allocation payload: {exc}")

    @app.post("/api/portfolio/stress-test")
    def portfolio_stress_test(req: StressTestRequest) -> Dict[str, Any]:
        try:
            return run_stress_test(allocations=req.allocations)
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid stress-test payload: {exc}")

    @app.post("/api/portfolio/rebalance")
    def portfolio_rebalance(req: RebalanceRequest) -> Dict[str, Any]:
        try:
            return compute_rebalance_plan(
                holdings=req.holdings,
                new_cash_inr=req.new_cash_inr,
                drift_threshold_pct=req.drift_threshold_pct,
            )
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid rebalance payload: {exc}")

    @app.get("/api/news")
    def instrument_news(q: str = Query(..., min_length=2, max_length=120)) -> Dict[str, Any]:
        return fetch_instrument_news(query=q, limit=6)

    @app.post("/api/holdings/audit")
    def holdings_audit(req: HoldingsAuditRequest) -> Dict[str, Any]:
        try:
            return audit_holdings_csv(csv_text=req.csv_text, income_slab_pct=req.income_slab_pct)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # ------------------------------------------------------------------
    # Watchlist & Price / Drawdown Alerts (Per-User Scoped)
    # ------------------------------------------------------------------
    @app.get("/api/watchlist")
    def list_watchlist(request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        items = db.list_watchlist(user_id=uid)
        return {"count": len(items), "user_id": uid, "items": items}

    @app.post("/api/watchlist")
    def add_watchlist(req: WatchlistRequest, request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        try:
            item = db.upsert_watchlist(
                opportunity_id=req.opportunity_id,
                entry_price=req.entry_price,
                units=req.units,
                note=req.note,
                user_id=uid,
            )
            return {"saved": True, "item": item}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.delete("/api/watchlist/{opp_id}")
    def remove_watchlist(opp_id: str, request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        ok = db.remove_watchlist(opp_id, user_id=uid)
        if not ok:
            raise HTTPException(status_code=404, detail=f"'{opp_id}' not found in watchlist.")
        return {"deleted": True, "opportunity_id": opp_id}

    @app.get("/api/alerts")
    def list_alerts(request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        items = db.list_alerts(user_id=uid)
        return {
            "count": len(items),
            "triggered_count": sum(1 for a in items if a["triggered"]),
            "items": items,
        }

    @app.post("/api/alerts")
    def create_alert(req: AlertRequest, request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        try:
            item = db.add_alert(
                opportunity_id=req.opportunity_id,
                condition=req.condition,
                threshold=req.threshold,
                note=req.note,
                user_id=uid,
            )
            return {"created": True, "item": item}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.delete("/api/alerts/{alert_id}")
    def delete_alert(alert_id: int, request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        ok = db.delete_alert(alert_id, user_id=uid)
        if not ok:
            raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found.")
        return {"deleted": True, "id": alert_id}

    @app.post("/api/alerts/test-telegram")
    def test_telegram_alert() -> Dict[str, Any]:
        if not is_telegram_configured():
            return {
                "sent": False,
                "configured": False,
                "detail": "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env to enable phone push alerts.",
            }
        res = send_telegram_message("<b>FinMatch AI</b> — Test alert connected! You'll be notified when Watchlist targets trigger.")
        return {"configured": True, **res}

    # ------------------------------------------------------------------
    # Goal-Based Planner, Saved Multi-Goal Tracker & Backtester
    # ------------------------------------------------------------------
    @app.get("/api/goals")
    def list_saved_goals(request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        items = db.list_goals(user_id=uid)
        return {"count": len(items), "items": items}

    @app.post("/api/goals")
    def save_goal_plan(req: GoalPlanRequest, request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        plan = build_goal_plan(
            target_amount_inr=req.target_amount_inr,
            years=req.years,
            expected_return_pct=req.expected_return_pct,
            current_corpus_inr=req.current_corpus_inr,
            inflation_pct=req.inflation_pct,
            adjust_for_inflation=req.adjust_for_inflation,
            goal_name=req.goal_name,
        )
        saved = db.save_goal(
            goal_name=plan["goal_name"],
            target_amount_inr=plan["nominal_target_inr"],
            current_corpus_inr=plan["current_corpus_inr"],
            years=plan["years"],
            expected_return_pct=plan["base_return_pct"],
            inflation_pct=plan["inflation_pct"],
            adjust_for_inflation=plan["adjust_for_inflation"],
            required_monthly_sip_inr=plan["scenarios"]["base"]["required_monthly_sip_inr"],
            user_id=uid,
        )
        return {"saved": True, "item": saved}

    @app.delete("/api/goals/{goal_id}")
    def delete_saved_goal(goal_id: int, request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        ok = db.delete_goal(goal_id, user_id=uid)
        if not ok:
            raise HTTPException(status_code=404, detail=f"Goal {goal_id} not found.")
        return {"deleted": True, "id": goal_id}
    @app.post("/api/goal/plan")
    def goal_plan(req: GoalPlanRequest) -> Dict[str, Any]:
        return build_goal_plan(
            target_amount_inr=req.target_amount_inr,
            years=req.years,
            expected_return_pct=req.expected_return_pct,
            current_corpus_inr=req.current_corpus_inr,
            inflation_pct=req.inflation_pct,
            adjust_for_inflation=req.adjust_for_inflation,
            goal_name=req.goal_name,
        )

    @app.get("/api/backtest/benchmarks")
    def backtest_benchmarks() -> Dict[str, Any]:
        return {"items": BENCHMARKS}

    @app.post("/api/backtest")
    def backtest(req: BacktestRequest) -> Dict[str, Any]:
        try:
            return run_backtest(
                db=db,
                opportunity_ids=req.opportunity_ids,
                benchmark_symbol=req.benchmark_symbol,
                period=req.period,
                initial_amount_inr=req.initial_amount_inr,
                risk_free_rate_pct=req.risk_free_rate_pct,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # ------------------------------------------------------------------
    # Risk Profiler & Live Market Analytics
    # ------------------------------------------------------------------
    @app.post("/api/risk-profile")
    def risk_profile(req: RiskProfileRequest) -> Dict[str, Any]:
        return compute_risk_profile(req.model_dump())

    @app.get("/api/analytics")
    def analytics() -> Dict[str, Any]:
        return db.get_analytics()

    # ------------------------------------------------------------------
    # Feedback & Saved Queries (Per-User Scoped)
    # ------------------------------------------------------------------
    @app.post("/api/feedback")
    def post_feedback(req: FeedbackRequest) -> Dict[str, Any]:
        if req.rating not in (-1, 1):
            raise HTTPException(status_code=400, detail="rating must be 1 or -1.")
        item = db.add_feedback(
            opportunity_id=req.opportunity_id,
            query_text=req.query_text,
            rating=req.rating,
            note=req.note,
        )
        return {"saved": True, "item": item, "summary": db.get_feedback_summary()}

    @app.get("/api/feedback")
    def get_feedback() -> Dict[str, Any]:
        return {"summary": db.get_feedback_summary(), "items": db.list_feedback(limit=50)}

    @app.get("/api/saved")
    def list_saved(request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        return {"items": db.list_saved_queries(user_id=uid)}

    @app.post("/api/saved")
    def create_saved(req: SaveQueryRequest, request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        return db.save_query(label=req.label, query_text=req.query_text, notes=req.notes, user_id=uid)

    @app.delete("/api/saved/{saved_id}")
    def remove_saved(saved_id: int, request: Request) -> Dict[str, Any]:
        uid = _resolve_user_id(request, secret_key)
        ok = db.delete_saved_query(saved_id, user_id=uid)
        if not ok:
            raise HTTPException(status_code=404, detail=f"Saved query {saved_id} not found.")
        return {"deleted": True, "id": saved_id}

    return app


app = create_app()
