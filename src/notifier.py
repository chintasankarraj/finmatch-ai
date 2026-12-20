"""
Optional Zero-Token Telegram Bot Alert Notifier.

Pure Python standard library (urllib) — sends push notifications to Telegram
only when TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are configured in .env.
Gracefully no-ops otherwise. Zero Gemini tokens used.
"""

from __future__ import annotations

import html
import json
import os
import urllib.request
from typing import Any, Dict, List


def is_telegram_configured() -> bool:
    return bool(
        os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        and os.getenv("TELEGRAM_CHAT_ID", "").strip()
    )


def send_telegram_message(text: str) -> Dict[str, Any]:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {
            "sent": False,
            "reason": "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are not set in .env.",
        }

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return {"sent": bool(data.get("ok")), "detail": "Sent via Telegram Bot API"}
    except Exception as exc:
        return {"sent": False, "reason": f"Telegram API error: {exc}"}


def notify_triggered_alerts(alerts: List[Dict[str, Any]]) -> Dict[str, Any]:
    triggered = [a for a in alerts if a.get("triggered")]
    if not triggered or not is_telegram_configured():
        return {"sent": False, "triggered_count": len(triggered)}

    lines = ["<b>FinMatch AI — Triggered Price Alerts</b>"]
    cond_lbl = {"price_above": "≥", "price_below": "≤", "drawdown_above": "Drawdown ≥"}
    for a in triggered[:10]:
        sym = html.escape(cond_lbl.get(a["condition"], str(a["condition"])))
        suffix = "%" if a["condition"] == "drawdown_above" else ""
        safe_name = html.escape(str(a.get("name", "")))
        safe_thr = html.escape(str(a.get("threshold", "")))
        safe_cur = html.escape(str(a.get("current_value", "")))
        lines.append(
            f"• <b>{safe_name}</b>: {sym} {safe_thr}{suffix} (Current: {safe_cur}{suffix})"
        )
    return send_telegram_message("\n".join(lines))
