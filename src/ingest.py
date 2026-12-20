"""
Pluggable Document & PDF Factsheet Ingestion Pipeline.

Supports ingesting real financial documents into SQLite:
  - .pdf  (multi-page text extraction via pypdf + structured field extraction)
  - .txt  (4 structured templates + flexible key-value fallback)
  - .md   (structured Markdown factsheets)
  - .json (single object or batch array)
  - .csv  (batch catalog rows)

Every record is normalized, validated against data/schema.json, and stored with
full raw extracted text and provenance.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.database import FinMatchDB
from src.extractor import (
    OpportunityExtractor,
    normalize_risk_label,
    parse_investment_amount,
    parse_return_info,
    parse_tenure_months,
)
from src.validator import load_schema, validate_opportunity_record


def extract_text_from_pdf_bytes(pdf_bytes: bytes) -> Tuple[str, int]:
    """Extracts text from a PDF binary payload using pypdf."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages_text: List[str] = []
    for i, page in enumerate(reader.pages, start=1):
        txt = page.extract_text() or ""
        if txt.strip():
            pages_text.append(f"--- Page {i} ---\n{txt.strip()}")
    return "\n\n".join(pages_text), len(reader.pages)


def _clean_md_line(line: str) -> str:
    s = line.strip()
    s = re.sub(r"^[#>\-\*\+]+\s*", "", s)
    s = s.replace("**", "").replace("__", "")
    return s.strip()


def _parse_kv_fallback(
    text: str, opp_id: str, source_document: str
) -> Tuple[Dict[str, Any], float]:
    """
    Flexible key-value + regex parser for real PDF factsheets, .txt, and .md files.
    """
    kv: Dict[str, str] = {}
    title_hint: Optional[str] = None

    for raw_line in text.splitlines():
        cleaned = _clean_md_line(raw_line)
        if not cleaned or cleaned.startswith("--- Page "):
            continue
        if raw_line.lstrip().startswith("#") and ":" not in cleaned and not title_hint:
            title_hint = cleaned
            continue
        if ":" in cleaned:
            k, v = cleaned.split(":", 1)
            k_low = k.strip().lower()
            v_str = v.strip()
            if k_low and v_str and len(k_low) < 48 and k_low not in kv:
                kv[k_low] = v_str
        elif not title_hint and 4 <= len(cleaned) <= 90:
            title_hint = cleaned

    def pick(*keys: str) -> Optional[str]:
        for key in keys:
            for k, v in kv.items():
                if key in k and v:
                    return v
        return None

    name = pick("scheme name", "fund name", "product name", "opportunity", "name", "title", "scheme") or title_hint
    provider = pick("fund house", "amc", "provider", "issuer", "asset manager", "manager", "institution", "bank")
    category = pick("category", "scheme category", "asset class", "type", "class", "segment")
    raw_min = pick("minimum investment", "min investment", "min application", "min sip", "min ticket", "ticket", "minimum")
    raw_tenure = pick("tenure", "holding period", "investment horizon", "horizon", "duration", "lock-in", "maturity")
    raw_risk = pick("riskometer", "risk level", "risk profile", "risk rating", "risk")
    raw_return = pick("expected return", "indicative return", "cagr", "1y return", "3y return", "return", "yield", "interest rate", "rate")
    explicit_id = pick("opportunity id", "opp id", "scheme code", "isin")

    # Free-text regex fallbacks for real PDF factsheets
    if not raw_min:
        m = re.search(
            r"(?:minimum\s+(?:investment|application|sip|amount)|min\.?\s*ticket)\s*(?:is|of|:)?\s*((?:₹|Rs\.?|INR)?\s*[0-9,]+(?:\.[0-9]+)?(?:\s*lakh)?)",
            text,
            re.IGNORECASE,
        )
        if m:
            raw_min = m.group(1)

    if not raw_tenure:
        m = re.search(
            r"(?:lock[-\s]?in|tenure|horizon|holding\s+period)\s*(?:is|of|:)?\s*([0-9]+(?:\s*(?:-|to)\s*[0-9]+)?\s*(?:months?|years?))",
            text,
            re.IGNORECASE,
        )
        if m:
            raw_tenure = m.group(1)

    if not raw_risk:
        m = re.search(
            r"\b(Very\s+High|Moderately\s+High|Moderate[-\s]High|Low\s+to\s+Moderate|Moderate|High|Low)\s+risk\b",
            text,
            re.IGNORECASE,
        )
        if m:
            raw_risk = m.group(1)

    if not raw_return:
        m = re.search(
            r"(?:CAGR|indicative\s+return|expected\s+return|yield|interest\s+rate)[^0-9]{0,20}([0-9]+(?:\.[0-9]+)?(?:\s*(?:-|to)\s*[0-9]+(?:\.[0-9]+)?)?\s*%)",
            text,
            re.IGNORECASE,
        )
        if m:
            raw_return = m.group(1)

    if explicit_id and re.match(r"^[A-Za-z0-9_-]{3,20}$", explicit_id):
        opp_id = explicit_id.upper()

    min_inv = parse_investment_amount(raw_min) if raw_min else None
    t_min, t_max = parse_tenure_months(raw_tenure) if raw_tenure else (None, None)
    if raw_tenure and re.search(r"\byears?\b", raw_tenure, re.IGNORECASE) and t_min is not None:
        t_min = round(t_min * 12.0, 2)
        t_max = round(t_max * 12.0, 2) if t_max is not None else t_min

    # Map "Very High" from Indian SEBI Riskometer to canonical "High"
    risk: Optional[str] = None
    if raw_risk:
        low_r = raw_risk.lower()
        if "very high" in low_r:
            risk = "High"
        elif "moderately low" in low_r:
            risk = "Low to Moderate"
        else:
            risk = normalize_risk_label(raw_risk)

    r_min, r_max, r_type = (
        parse_return_info(raw_return) if raw_return else (None, None, "market-linked")
    )
    if r_type not in {"indicative", "range", "market-linked"}:
        r_type = "market-linked"

    found = sum(1 for val in (name, provider, category, min_inv, risk, raw_return) if val is not None)
    confidence = round(found / 6.0, 2)

    record = {
        "opportunity_id": opp_id,
        "name": (name or "").strip()[:160],
        "provider": (provider or "").strip()[:100],
        "category": (category or "").strip()[:80],
        "minimum_investment_inr": min_inv if min_inv is not None else 0,
        "tenure_min_months": t_min,
        "tenure_max_months": t_max,
        "risk": risk or "",
        "expected_return_min_pct": r_min,
        "expected_return_max_pct": r_max,
        "return_type": r_type,
        "source_document": source_document,
        "extraction_confidence": confidence,
        "market": "uploaded",
        "currency": "INR",
        "data_source": "document_upload",
    }
    return record, confidence


def _normalize_structured_dict(
    raw: Dict[str, Any], default_id: str, source_document: str
) -> Dict[str, Any]:
    opp_id = str(raw.get("opportunity_id") or default_id).strip().upper()
    name = str(raw.get("name") or "").strip()
    provider = str(raw.get("provider") or "").strip()
    category = str(raw.get("category") or "").strip()

    raw_ticket = raw.get("minimum_investment_inr")
    if isinstance(raw_ticket, (int, float)) and not isinstance(raw_ticket, bool):
        min_inv: Any = int(raw_ticket) if float(raw_ticket).is_integer() else float(raw_ticket)
    else:
        parsed_inv = parse_investment_amount(str(raw_ticket or ""))
        min_inv = parsed_inv if parsed_inv is not None else 0

    def _to_opt_float(val: Any) -> Optional[float]:
        if val is None:
            return None
        s = str(val).strip()
        if s == "" or s.lower() in {"null", "none", "n/a", "variable"}:
            return None
        try:
            return float(s)
        except ValueError:
            return None

    t_min = _to_opt_float(raw.get("tenure_min_months"))
    t_max = _to_opt_float(raw.get("tenure_max_months"))
    if t_min is None and t_max is None and raw.get("tenure"):
        t_min, t_max = parse_tenure_months(str(raw["tenure"]))

    raw_risk = str(raw.get("risk") or "").strip()
    norm_risk = normalize_risk_label(raw_risk) or raw_risk

    r_min = _to_opt_float(raw.get("expected_return_min_pct"))
    r_max = _to_opt_float(raw.get("expected_return_max_pct"))
    raw_ret_type = str(raw.get("return_type") or "").strip().lower()
    if not raw_ret_type and raw.get("expected_return"):
        r_min, r_max, raw_ret_type = parse_return_info(str(raw["expected_return"]))
    if not raw_ret_type:
        if r_min is None and r_max is None:
            raw_ret_type = "market-linked"
        elif r_min is not None and r_max is not None and r_min != r_max:
            raw_ret_type = "range"
        else:
            raw_ret_type = "indicative"

    conf_val = _to_opt_float(raw.get("extraction_confidence"))
    if conf_val is None:
        conf_val = 1.0

    return {
        "opportunity_id": opp_id,
        "name": name,
        "provider": provider,
        "category": category,
        "minimum_investment_inr": min_inv,
        "tenure_min_months": t_min,
        "tenure_max_months": t_max,
        "risk": norm_risk,
        "expected_return_min_pct": r_min,
        "expected_return_max_pct": r_max,
        "return_type": raw_ret_type,
        "source_document": str(raw.get("source_document") or source_document).strip(),
        "extraction_confidence": conf_val,
        "market": str(raw.get("market") or "uploaded"),
        "currency": str(raw.get("currency") or "INR"),
        "data_source": "document_upload",
    }


def ingest_pdf_base64(
    content_base64: str,
    filename: str,
    db: FinMatchDB,
    schema_path: str = "data/schema.json",
) -> Dict[str, Any]:
    """Decodes a base64-encoded PDF factsheet, extracts text via pypdf, and ingests it."""
    # Strip data URL prefix if present (e.g. "data:application/pdf;base64,...")
    b64 = content_base64.split(",", 1)[1] if "," in content_base64 else content_base64
    try:
        pdf_bytes = base64.b64decode(b64)
    except Exception as exc:
        return {
            "filename": filename,
            "format": "pdf",
            "page_count": 0,
            "extracted_text_preview": "",
            "accepted_count": 0,
            "rejected_count": 1,
            "accepted": [],
            "rejected": [{"item": filename, "errors": [f"Invalid base64 PDF payload: {exc}"]}],
        }

    try:
        text, page_count = extract_text_from_pdf_bytes(pdf_bytes)
    except Exception as exc:
        return {
            "filename": filename,
            "format": "pdf",
            "page_count": 0,
            "extracted_text_preview": "",
            "accepted_count": 0,
            "rejected_count": 1,
            "accepted": [],
            "rejected": [{"item": filename, "errors": [f"Could not read PDF: {exc}"]}],
        }

    if not text.strip():
        return {
            "filename": filename,
            "format": "pdf",
            "page_count": page_count,
            "extracted_text_preview": "",
            "accepted_count": 0,
            "rejected_count": 1,
            "accepted": [],
            "rejected": [
                {
                    "item": filename,
                    "errors": [
                        "PDF contains no selectable text (it may be a scanned image). Try a text-based PDF or paste text manually."
                    ],
                }
            ],
        }

    report = ingest_content(text, filename=filename, db=db, schema_path=schema_path)
    report["format"] = "pdf"
    report["page_count"] = page_count
    report["extracted_text_preview"] = text[:1800]
    return report


def ingest_content(
    content: str,
    filename: str,
    db: FinMatchDB,
    schema_path: str = "data/schema.json",
) -> Dict[str, Any]:
    schema = load_schema(schema_path)
    ext = Path(filename).suffix.lower().lstrip(".") or "txt"
    accepted: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []

    if ext == "json":
        try:
            payload = json.loads(content)
        except json.JSONDecodeError as exc:
            return {
                "filename": filename,
                "format": ext,
                "accepted_count": 0,
                "rejected_count": 1,
                "accepted": [],
                "rejected": [{"item": filename, "errors": [f"Invalid JSON: {exc}"]}],
            }
        items = payload if isinstance(payload, list) else [payload]
        for idx, raw_item in enumerate(items, start=1):
            if not isinstance(raw_item, dict):
                rejected.append({"item": f"row_{idx}", "errors": ["JSON entry must be an object."]})
                continue
            default_id = db.next_custom_id()
            norm = _normalize_structured_dict(raw_item, default_id, filename)
            ok, errs = validate_opportunity_record(norm, schema)
            if ok:
                db.upsert_opportunity(
                    norm,
                    raw_text=json.dumps(raw_item, indent=2),
                    source_format="json",
                    is_core=False,
                )
                accepted.append(norm)
            else:
                rejected.append({"item": norm["opportunity_id"], "errors": errs})

    elif ext == "csv":
        reader = csv.DictReader(io.StringIO(content))
        rows = list(reader)
        if not rows:
            return {
                "filename": filename,
                "format": ext,
                "accepted_count": 0,
                "rejected_count": 1,
                "accepted": [],
                "rejected": [{"item": filename, "errors": ["CSV contains no data rows."]}],
            }
        for idx, row in enumerate(rows, start=1):
            default_id = db.next_custom_id()
            norm = _normalize_structured_dict(row, default_id, f"{filename}#row{idx}")
            ok, errs = validate_opportunity_record(norm, schema)
            if ok:
                raw_text = "\n".join(f"{k}: {v}" for k, v in row.items() if v is not None)
                db.upsert_opportunity(
                    norm,
                    raw_text=raw_text,
                    source_format="csv",
                    is_core=False,
                )
                accepted.append(norm)
            else:
                rejected.append({"item": norm["opportunity_id"] or f"row_{idx}", "errors": errs})

    else:
        default_id = db.next_custom_id()
        safe_doc_name = filename or f"{default_id}.{ext}"
        record = None
        if ext == "txt":
            try:
                tmp_rec = OpportunityExtractor(schema_path=schema_path).extract_from_text(
                    content, source_document=safe_doc_name
                )
                if tmp_rec and tmp_rec.get("opportunity_id"):
                    if not re.match(r"^(?:OPP|DOC)\d{3,}$", str(tmp_rec.get("opportunity_id", "")), re.IGNORECASE):
                        tmp_rec["opportunity_id"] = default_id
                    ok_tmp, _ = validate_opportunity_record(tmp_rec, schema)
                    if ok_tmp:
                        tmp_rec["market"] = "uploaded"
                        tmp_rec["currency"] = "INR"
                        tmp_rec["data_source"] = "document_upload"
                        record = tmp_rec
            except Exception:
                record = None

        if record is None:
            record, _ = _parse_kv_fallback(content, default_id, safe_doc_name)

        ok, errs = validate_opportunity_record(record, schema)
        if ok:
            db.upsert_opportunity(
                record,
                raw_text=content,
                source_format=ext if ext in {"txt", "md", "pdf"} else "txt",
                is_core=False,
            )
            accepted.append(record)
        else:
            rejected.append(
                {
                    "item": record.get("opportunity_id", default_id),
                    "errors": errs,
                    "partial_extraction": record,
                }
            )

    return {
        "filename": filename,
        "format": ext,
        "accepted_count": len(accepted),
        "rejected_count": len(rejected),
        "accepted": accepted,
        "rejected": rejected,
    }
