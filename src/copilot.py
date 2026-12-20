"""
Grounded AI Advisor Copilot for FinMatch AI.

Dual-mode architecture:
  1. Gemini Mode  : Activated automatically when GEMINI_API_KEY is set in env / .env.
                    Uses strict retrieved live context + anti-hallucination guardrails.
  2. Offline Mode : Deterministic RAG-grounded financial reasoning engine requiring
                    zero API keys and zero network calls.

Every claim cites exact live instruments from SQLite and refuses guaranteed-return promises.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from src.database import FinMatchDB
from src.search_engine import FinMatchSearchEngine

GUARANTEE_RE = re.compile(
    r"\b(?:guarantee|guaranteed|assured|risk[-\s]?free|zero\s+risk|100%\s+safe)\b",
    re.IGNORECASE,
)


def _format_context_row(o: Dict[str, Any]) -> str:
    price_str = (
        f"${o['latest_price']:.2f} (≈₹{o['latest_price_inr']:,.0f})"
        if o.get("currency") == "USD" and o.get("latest_price") is not None
        else (f"₹{o['latest_price']:,.2f}" if o.get("latest_price") is not None else "N/A")
    )
    c1 = f"{o['cagr_1y_pct']:+.2f}%" if o.get("cagr_1y_pct") is not None else "N/A"
    c3 = f"{o['cagr_3y_pct']:+.2f}%" if o.get("cagr_3y_pct") is not None else "N/A"
    vol = f"{o['volatility_pct']:.2f}%" if o.get("volatility_pct") is not None else "N/A"
    dd = f"-{o['max_drawdown_pct']:.2f}%" if o.get("max_drawdown_pct") is not None else "N/A"
    return (
        f"- [{o['opportunity_id']}] {o['name']} | Market: {o.get('market')} | "
        f"Provider: {o.get('provider')} | Category: {o.get('category')} | "
        f"Price/NAV: {price_str} | Risk: {o.get('risk')} | 1Y CAGR: {c1} | 3Y CAGR: {c3} | "
        f"Volatility: {vol} | Max DD: {dd} | Min Ticket: ₹{(o.get('minimum_investment_inr') or 0):,.0f} | "
        f"Source: {o.get('data_source')}"
    )


def _retrieve_relevant_context(
    message: str, engine: FinMatchSearchEngine, top_k: int = 6
) -> List[Dict[str, Any]]:
    low = message.lower()
    opps = engine.opportunities
    if not opps:
        return []

    # Direct ID, symbol, or fuzzy name token check first (so e.g. "Gold BeES" or "Nifty 50" is ALWAYS included)
    direct: List[Dict[str, Any]] = []
    if any(k in low for k in ("tax", "80c", "elss", "ltcg", "stcg")):
        for o in opps:
            if "elss" in o.get("category", "").lower() or "elss" in o.get("name", "").lower():
                direct.append(o)
    name_aliases = (
        ("gold bees", "goldbees"),
        ("liquid bees", "liquidbees"),
        ("nifty bees", "niftybees"),
        ("nifty 50", "nifty 50"),
        ("s&p 500", "spy"),
        ("sp 500", "spy"),
        ("parag parikh", "parag parikh"),
        ("hdfc liquid", "hdfc liquid"),
        ("hdfc gilt", "hdfc gilt"),
        ("hdfc flexi", "hdfc flexi"),
        ("hdfc mid", "hdfc mid"),
        ("nippon india small", "small cap"),
        ("apple", "aapl"),
        ("microsoft", "msft"),
        ("nvidia", "nvda"),
        ("google", "googl"),
        ("reliance", "reliance"),
    )
    for o in opps:
        oid = str(o.get("opportunity_id", "")).lower()
        sym = str(o.get("external_symbol") or "").lower().replace(".ns", "")
        o_name = str(o.get("name", "")).lower()
        matched_direct = False
        if oid and oid in low:
            matched_direct = True
        elif sym and len(sym) >= 2 and re.search(rf"\b{re.escape(sym)}\b", low):
            matched_direct = True
        else:
            for phrase, needle in name_aliases:
                if phrase in low and (needle in o_name or needle in sym):
                    matched_direct = True
                    break
        if matched_direct:
            direct.append(o)

    # Also run hybrid semantic search
    sres = engine.search(message, top_k=top_k, mode="hybrid", log_to_db=False)
    by_id = {o["opportunity_id"]: o for o in opps}
    picked: Dict[str, Dict[str, Any]] = {o["opportunity_id"]: o for o in direct}
    for r in sres.get("results", []):
        if r["opportunity_id"] in by_id:
            picked[r["opportunity_id"]] = by_id[r["opportunity_id"]]
    for d in sres.get("diagnostics", []):
        if d["opportunity_id"] in by_id:
            picked[d["opportunity_id"]] = by_id[d["opportunity_id"]]

    # If still sparse (e.g. generic "safest" or "best return" question), sort meaningfully
    if len(picked) < 3:
        if any(k in low for k in ("safe", "low risk", "emergency", "liquid", "defensive", "drawdown")):
            candidates = sorted(opps, key=lambda x: x.get("volatility_pct") if x.get("volatility_pct") is not None else 999)
        elif any(k in low for k in ("top", "best", "highest", "return", "perform")):
            candidates = sorted(opps, key=lambda x: x.get("cagr_1y_pct") if x.get("cagr_1y_pct") is not None else -999, reverse=True)
        elif any(k in low for k in ("tax", "80c", "elss")):
            candidates = [o for o in opps if "elss" in o.get("category", "").lower() or "elss" in o.get("name", "").lower()]
        elif any(k in low for k in ("pdf", "upload", "document", "factsheet")):
            candidates = [o for o in opps if o.get("market") == "uploaded"]
        else:
            candidates = opps[:top_k]
        for c in candidates[:top_k]:
            picked[c["opportunity_id"]] = c

    return list(picked.values())[:top_k]


def _call_gemini_api(
    message: str,
    context_rows: List[Dict[str, Any]],
    history: List[Dict[str, str]],
) -> Tuple[Optional[str], Optional[str]]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None, None

    context_block = "\n".join(_format_context_row(o) for o in context_rows) or "(No matching instruments)"
    system_prompt = (
        "You are FinMatch AI Copilot, an objective, evidence-grounded wealth research assistant.\n"
        "STRICT RULES:\n"
        "1. Only cite numbers, prices, CAGRs, volatility, drawdowns, and IDs present in LIVE CONTEXT below.\n"
        "2. NEVER promise or imply guaranteed returns. Clearly state past performance is not guaranteed.\n"
        "3. State briefly that you provide informational research, not SEBI/SEC-registered personal advice.\n"
        "4. Keep responses concise, structured with bullet points, and reference IDs like [MF-122639] or [Y-SPY].\n\n"
        f"LIVE CONTEXT:\n{context_block}"
    )

    contents: List[Dict[str, Any]] = []
    for h in history[-4:]:
        role = "model" if h.get("role") == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": str(h.get("content", ""))}]})
    contents.append({"role": "user", "parts": [{"text": message}]})

    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 700},
    }
    body_bytes = json.dumps(payload).encode("utf-8")

    preferred = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
    model_candidates = []
    for m in (preferred, "gemini-3.5-flash-lite", "gemini-flash-latest", "gemini-3.5-flash"):
        if m and m not in model_candidates:
            model_candidates.append(m)

    for model_name in model_candidates:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
        req = urllib.request.Request(
            url,
            data=body_bytes,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=18) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            parts = data["candidates"][0]["content"]["parts"]
            text = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
            if text:
                return text, model_name
        except Exception:
            continue
    return None, None


def _offline_grounded_reply(
    message: str,
    context_rows: List[Dict[str, Any]],
    all_opps: List[Dict[str, Any]],
) -> str:
    low = message.lower()
    lines: List[str] = []

    if GUARANTEE_RE.search(message):
        lines.append(
            "⛔ **Guardrail Notice:** No market-linked mutual fund, ETF, or stock in this catalog offers **guaranteed or risk-free returns**. All historical figures below are past performance only."
        )
        lines.append("")

    if any(k in low for k in ("tax", "80c", "elss", "ltcg", "stcg")):
        elss = [o for o in all_opps if "elss" in o.get("category", "").lower() or "elss" in o.get("name", "").lower()]
        lines.append("**India Tax & ELSS Overview (FY 2024–25+ indicative rules):**")
        lines.append("• **Equity / Equity ETFs:** STCG (≤12m) = **20%** · LTCG (>12m) = **12.5%** above **₹1.25L/yr** exemption.")
        lines.append("• **Debt / Liquid / Gilt:** Taxed at your **marginal income tax slab**.")
        lines.append("• **US / Global Holdings:** LTCG (>24m) = **12.5%** · ≤24m at slab rate (remember Schedule FA disclosure).")
        if elss:
            lines.append("• **ELSS Tax-Saver funds in live catalog** (3-yr lock-in, Old Regime Sec 80C up to ₹1.5L):")
            for o in elss[:3]:
                c1 = f"{o['cagr_1y_pct']:+.2f}%" if o.get("cagr_1y_pct") is not None else "N/A"
                lines.append(f"  - **{o['name']}** (`{o['opportunity_id']}`) — 1Y CAGR: **{c1}**, Vol: **{o.get('volatility_pct', 'N/A')}%**")
        return "\n".join(lines)

    if any(k in low for k in ("pdf", "upload", "factsheet", "document")):
        uploaded = [o for o in all_opps if o.get("market") == "uploaded"]
        if not uploaded:
            return "You haven't uploaded any PDF or custom factsheets yet. Open **Upload PDF** to drop a real factsheet, bank FD brochure, or CSV — then ask me to summarize it!"
        lines.append(f"Found **{len(uploaded)} uploaded document(s)** in your catalog:")
        for o in uploaded[:4]:
            snippet = (o.get("raw_text") or "").replace("\n", " ")[:180]
            lines.append(f"• **{o['name']}** (`{o['opportunity_id']}`) — Min ₹{o['minimum_investment_inr']:,.0f}, Risk: **{o['risk']}**, Source: `{o['source_document']}`")
            if snippet:
                lines.append(f"  _{snippet}..._")
        return "\n".join(lines)

    if any(k in low for k in ("compare", " vs ", "versus", "difference")) and len(context_rows) >= 2:
        a, b = context_rows[0], context_rows[1]
        lines.append(f"**Side-by-Side Grounded Comparison:**")
        for o in (a, b):
            c1 = f"{o['cagr_1y_pct']:+.2f}%" if o.get("cagr_1y_pct") is not None else "N/A"
            c3 = f"{o['cagr_3y_pct']:+.2f}%" if o.get("cagr_3y_pct") is not None else "N/A"
            lines.append(
                f"• **{o['name']}** (`{o['opportunity_id']}`): 1Y **{c1}** · 3Y **{c3}** · Vol **{o.get('volatility_pct', 'N/A')}%** · Max DD **-{o.get('max_drawdown_pct', 'N/A')}%** · Risk **{o['risk']}**"
            )
        if a.get("volatility_pct") is not None and b.get("volatility_pct") is not None:
            safer = a if a["volatility_pct"] < b["volatility_pct"] else b
            lines.append(f"\nLower realized volatility: **{safer['name'].split(' - ')[0]}** (`{safer['volatility_pct']}%`). Use the **Backtest** tab for full Sharpe/Alpha/Correlation.")
        return "\n".join(lines)

    if not context_rows:
        return "I couldn't find matching live instruments for that query. Try syncing live feeds or asking about **emergency cash**, **gold ETFs**, **ELSS tax savers**, **US tech**, or **top performers**."

    if any(k in low for k in ("safe", "low risk", "emergency", "liquid", "defensive")):
        context_rows = sorted(
            context_rows,
            key=lambda x: x.get("volatility_pct") if x.get("volatility_pct") is not None else 999,
        )
        lines.append("**Lowest-Volatility Defensive Options (from live data):**")
    elif any(k in low for k in ("top", "best", "highest", "return", "perform")):
        context_rows = sorted(
            context_rows,
            key=lambda x: x.get("cagr_1y_pct") if x.get("cagr_1y_pct") is not None else -999,
            reverse=True,
        )
        lines.append("**Strongest Trailing 1Y Performers in Context:**")
    else:
        lines.append("**Live Grounded Insights from Your Catalog:**")

    for o in context_rows[:4]:
        c1 = f"{o['cagr_1y_pct']:+.2f}%" if o.get("cagr_1y_pct") is not None else "N/A"
        vol = f"{o['volatility_pct']:.2f}%" if o.get("volatility_pct") is not None else "N/A"
        dd = f"-{o['max_drawdown_pct']:.2f}%" if o.get("max_drawdown_pct") is not None else "N/A"
        p = f"${o['latest_price']:.2f}" if o.get("currency") == "USD" and o.get("latest_price") is not None else (f"₹{o['latest_price']:,.2f}" if o.get("latest_price") is not None else "—")
        lines.append(
            f"• **{o['name']}** (`{o['opportunity_id']}`) — Price/NAV **{p}**, 1Y CAGR **{c1}**, Vol **{vol}**, Max DD **{dd}**, Risk **{o['risk']}**"
        )

    lines.append("\n_Informational research only — trailing returns are not guaranteed. Set `GEMINI_API_KEY` to enable conversational LLM synthesis._")
    return "\n".join(lines)


def ask_copilot(
    db: FinMatchDB,
    engine: FinMatchSearchEngine,
    message: str,
    history: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    hist = history or []
    context_rows = _retrieve_relevant_context(message, engine, top_k=6)

    llm_answer, used_model = _call_gemini_api(message, context_rows, hist)
    if llm_answer:
        answer = llm_answer
        engine_mode = used_model or "gemini-3.5-flash-lite"
    else:
        answer = _offline_grounded_reply(message, context_rows, engine.opportunities)
        engine_mode = "grounded-offline"

    citations = [
        {
            "opportunity_id": o["opportunity_id"],
            "name": o["name"].split(" - ")[0],
            "market": o.get("market", "uploaded"),
            "risk": o.get("risk"),
            "cagr_1y_pct": o.get("cagr_1y_pct"),
        }
        for o in context_rows[:5]
    ]

    return {
        "reply": answer,
        "engine_mode": engine_mode,
        "gemini_enabled": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        "guardrail_triggered": bool(GUARANTEE_RE.search(message)),
        "citations": citations,
    }
