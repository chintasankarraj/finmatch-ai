# FinMatch AI v3.0 — Real-Time Wealth Discovery & Portfolio Engine

A full-stack, production-ready financial discovery, live screening, portfolio optimization, historical backtesting, goal planning, PDF factsheet parsing, and grounded AI advisor platform powered by real-time public market feeds.

- **India Mutual Funds** via free public **AMFI / `api.mfapi.in`** (daily NAVs, multi-year history, live search across thousands of Direct-Growth schemes)
- **India ETFs & Stocks** via **Yahoo Finance** (`LIQUIDBEES.NS`, `LTGILTBEES.NS`, `GOLDBEES.NS`, `NIFTYBEES.NS`, `JUNIORBEES.NS`, `ITBEES.NS`, `RELIANCE.NS`)
- **Global / US ETFs & Stocks** via **Yahoo Finance** (`SGOV`, `BND`, `GLD`, `SPY`, `VTI`, `QQQ`, `AAPL`, `MSFT`, `GOOGL`, `NVDA` + add any ticker live)
- **Live `USD/INR` FX Rate** (`USDINR=X`) with instant **`₹ INR` ↔ `$ USD`** display toggle
- **Real PDF Factsheet Upload** (`pypdf`) + `.txt`, `.md`, `.json`, `.csv` ingestion

> **Disclaimer**: All prices/NAVs reflect live public feeds. Trailing 1Y/3Y CAGRs, backtests, tax estimates, and goal/SIP projections are informational only — **never guaranteed future returns** and **not SEBI/SEC-registered investment advice**.

---

## Complete Feature Suite

### Core & Tier 1 (Wealth Intelligence)
- **Live Search** — Natural-language constraint parsing, editable chips, **Semantic Concept Expansion + BM25F + TF-IDF** hybrid ranking, weight sliders, sorting (`Fit Score`, `1Y CAGR`, `3Y CAGR`, `Lowest Risk`, `Return/Vol Ratio`, `Lowest Ticket`), radial SVG score rings, 1Y gradient area sparklines, and hard **non-guarantee / unknown-provider guardrails**.
- **Markets & Add Live** — Filterable catalog, live AMFI mutual fund search & add, on-demand Yahoo Finance ticker fetcher, **Safe Income & Cash Comparison** (indicative Bank FDs & RBI T-Bills vs. live Liquid/Gilt/Treasury funds across tax slabs), and **CSV export**.
- **Goal-Based Planner (`Goals`)** — Reverse-calculates monthly SIP & lumpsum across Conservative/Base/Optimistic scenarios with inflation adjustment, milestone SVG chart, one-click portfolio matching, and a persistent **Saved Multi-Goal Tracker** with progress bars (per-user scoped).
- **Real Historical Backtester (`Backtest`)** — Aligned 1Y/3Y/5Y **Growth of ₹1,00,000** vs. Nifty 50 / S&P 500 / Gold / Liquid, Equal-Weight Blend, **Sharpe, Alpha, Beta, Max Drawdown**, Underwater Drawdown curve, and **Pairwise Correlation Matrix** heatmap.
- **Watchlist & Alerts (`Watchlist`)** — Persistent live P&L tracker (entry price, units, sparkline) + real-time **`Price ≥`**, **`Price ≤`**, and **`Drawdown ≥ %`** alerts with live triggered nav badge and **optional Telegram Bot phone push notifications** (`Test Telegram`).
- **Portfolio Builder + Tax & Overlap (`Portfolio`)** — Constrained multi-asset allocation, HHI diversification score, interactive SVG donut chart, **Compare All**, **Backtest**, **CSV export**, **One-Click Print / PDF Report** (`@media print`), duplicate **Nifty 50 / category / provider concentration checks**, and FY 2024–25+ **India capital gains & ELSS 80C tax estimator**.
- **Chart & Info + SIP Simulator** — Full 1Y price curve, volatility, drawdown, Return/Vol ratio, and interactive **Monthly SIP / Lumpsum compounding simulator**.
- **Risk Profiler**, **PDF & Doc Upload (`pypdf`)**, **Market Analytics** (interactive Risk vs. 1Y Return scatter plot), **`⌘K` Command Palette**, live scrolling ticker tape, and persistent Dark/Light theme.

### Tier 2 (AI & Intelligence)
- **Grounded AI Advisor Copilot (`✦ Ask AI`)** — Dual-mode floating assistant: auto-uses **`gemini-3.5-flash-lite`** (with automatic fallback to `gemini-flash-latest` / `gemini-3.5-flash`) when `GEMINI_API_KEY` is set, or runs the deterministic **RAG-grounded offline engine** using your live SQLite rows & uploaded PDFs with clickable live citations.
- **Hybrid Semantic Search** — Domain concept expansion blended with field-weighted **BM25F + TF-IDF** (sub-5ms offline).
- **Fixed Deposit & RBI T-Bill Reference** — Side-by-side post-tax comparison against live liquid/gilt funds across income slabs.

### Tier 3 (Production / SaaS Readiness)
- **Optional User Accounts & Auth** — Pure standard-library **PBKDF2-HMAC-SHA256** (200k iterations, random salt, constant-time verify) + signed expiring **HMAC-SHA256** bearer tokens. Guest mode stays instant; signed-in users get isolated per-user **Watchlist**, **Price Alerts**, **Saved Goals**, and **Saved Queries**.
- **Scheduled Background Live Sync** — Daemon thread silently refreshes AMFI/Yahoo/FX feeds on `FINMATCH_AUTO_SYNC_HOURS` (default `6` hours).
- **Hardening & Observability** — Security headers (`nosniff`, `DENY`, `Referrer-Policy`, `Permissions-Policy`), sliding-window rate limiter on auth/sync/copilot/ingest, and `GET /api/metrics`.
- **Cloud Deploy Configs** — Ready for **Render** (`render.yaml`), **Railway** (`railway.json`), **Docker** (`Dockerfile`, `docker-compose.yml`), and `.env.example`.

---

## Quick Start (Local)

```bash
pip install -r requirements-app.txt
cp .env.example .env   # optional: set GEMINI_API_KEY / FINMATCH_SECRET_KEY
python run_app.py --port 8050
```

Open:
- **Dashboard**: `http://127.0.0.1:8050`
- **API Docs**: `http://127.0.0.1:8050/docs`
- **Metrics**: `http://127.0.0.1:8050/api/metrics`

*(Note: All features except `✦ Ask AI` are 100% zero-Gemini-token — live market sync, goals, portfolio builder, PDF reports, backtests, and Telegram alerts use no AI tokens.)*

## Deploy

- **Docker**: `docker compose up --build`
- **Render**: Connect this repo and deploy via included `render.yaml` (free tier, auto-syncs live feeds on boot; for persistent SQLite storage across restarts, upgrade to a paid plan and add a disk).
- **Railway**: Connect this repo and deploy via included `railway.json` (uses `Dockerfile` + `/api/health`).

## Testing

```bash
python -m unittest discover -s tests -v
node --check app/static/app.js
```

## Key Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | *(empty)* | Optional: enables `gemini-3.5-flash-lite` (with fallback) in Copilot |
| `TELEGRAM_BOT_TOKEN` | *(empty)* | Optional: Telegram Bot API token for phone push alerts |
| `TELEGRAM_CHAT_ID` | *(empty)* | Optional: target Telegram chat ID for phone push alerts |
| `FINMATCH_SECRET_KEY` | *(auto-generated)* | Secret key for HMAC session tokens |
| `FINMATCH_AUTO_SYNC_HOURS` | `6` | Background live feed sync interval (`0` disables) |
| `FINMATCH_DB_PATH` | `outputs/finmatch.db` | SQLite database file path |
| `PORT` | `8000` | Server port (pass `--port 8050` if `8000` is busy locally) |
