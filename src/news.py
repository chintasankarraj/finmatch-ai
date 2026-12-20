"""
Zero-Token Live Market News Feed (via free public Google News RSS).

Pure Python stdlib (urllib + xml.etree.ElementTree) with 15-minute TTL caching.
Burns ZERO Gemini API tokens.
"""

from __future__ import annotations

import html
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Tuple

USER_AGENT = "Mozilla/5.0 (FinMatchAI/3.1; News Feed Reader)"
_NEWS_CACHE: Dict[str, Tuple[float, List[Dict[str, str]]]] = {}
_CACHE_TTL_SECONDS = 900  # 15 min


def _strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", html.unescape(text or "")).strip()


def fetch_instrument_news(query: str, limit: int = 6) -> Dict[str, Any]:
    clean_q = re.sub(r"\s*-\s*Direct\s+Plan.*", "", query or "", flags=re.IGNORECASE).strip()
    clean_q = re.sub(r"\.NS$|\.BO$", "", clean_q).strip()
    if not clean_q:
        return {"query": query, "count": 0, "items": [], "cached": False}

    key = clean_q.lower()
    now = time.time()
    cached = _NEWS_CACHE.get(key)
    if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
        return {"query": clean_q, "count": len(cached[1][:limit]), "items": cached[1][:limit], "cached": True}

    encoded = urllib.parse.quote(f"{clean_q} finance OR stock OR fund")
    url = f"https://news.google.com/rss/search?q={encoded}&hl=en-IN&gl=IN&ceid=IN:en"
    items: List[Dict[str, str]] = []
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=8) as resp:
            xml_bytes = resp.read()
        root = ET.fromstring(xml_bytes)
        for el in root.findall(".//item")[:10]:
            title = _strip_html(el.findtext("title") or "")
            link = (el.findtext("link") or "").strip()
            pub_date = (el.findtext("pubDate") or "").strip()
            src_el = el.find("source")
            source = (src_el.text or "").strip() if src_el is not None else "Google News"
            # Remove trailing " - Source" duplicate from title
            if source and title.endswith(f" - {source}"):
                title = title[: -(len(source) + 3)].strip()
            if title and link.startswith(("http://", "https://")):
                items.append(
                    {
                        "title": title,
                        "source": source,
                        "published": pub_date[:16] if pub_date else "",
                        "link": link,
                    }
                )
        if len(_NEWS_CACHE) >= 128:
            expired = [k for k, v in _NEWS_CACHE.items() if (now - v[0]) >= _CACHE_TTL_SECONDS]
            for k in expired:
                _NEWS_CACHE.pop(k, None)
            if len(_NEWS_CACHE) >= 128:
                oldest_key = min(_NEWS_CACHE, key=lambda k: _NEWS_CACHE[k][0])
                _NEWS_CACHE.pop(oldest_key, None)
        _NEWS_CACHE[key] = (now, items)
    except Exception:
        return {"query": clean_q, "count": 0, "items": [], "cached": False}

    return {"query": clean_q, "count": len(items[:limit]), "items": items[:limit], "cached": False}
