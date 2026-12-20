"""
Opportunity Document Extraction and Normalization Module.

Extracts structured, normalized records from unstructured financial opportunity
documents, strictly conforming to data/schema.json and handling variations
in currency representations, tenure syntax, risk categories, and return types.
"""

from typing import Dict, Any, Optional, Tuple, List
from pathlib import Path
import re
import os

from src.validator import (
    validate_opportunity_record,
    CANONICAL_RISK_LEVELS,
    VALID_RETURN_TYPES,
)


def parse_investment_amount(raw_text: str) -> Optional[int]:
    """
    Normalizes diverse Indian currency / investment amount expressions to integer INR.

    Supported patterns:
        - "₹100,000", "₹1,000,000", "₹50,000"
        - "Rs. 25,000", "Rs 10,000", "Rs.50,000"
        - "1 lakh", "2 lakh", "2.5 lakh", "3 lakh", "5 lakh"
        - Plain numeric values e.g. "50000"
    """
    if not raw_text:
        return None

    cleaned = raw_text.strip()
    # Remove commas
    cleaned = cleaned.replace(",", "")

    # Check for lakh expression (e.g. "2 lakh", "1.5 lakh")
    lakh_match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*lakh", cleaned, re.IGNORECASE)
    if lakh_match:
        try:
            lakh_val = float(lakh_match.group(1))
            return int(lakh_val * 100_000)
        except (ValueError, TypeError):
            return None

    # Check for currency symbols or text with digits (₹, Rs., Rs, INR)
    # Extracts the first contiguous numeric value
    num_match = re.search(r"(?:₹|Rs\.?|INR)?\s*([0-9]+(?:\.[0-9]+)?)", cleaned, re.IGNORECASE)
    if num_match:
        try:
            return int(float(num_match.group(1)))
        except (ValueError, TypeError):
            return None

    return None


def parse_tenure_months(raw_text: str) -> Tuple[Optional[float], Optional[float]]:
    """
    Normalizes tenure strings to (min_months, max_months).

    Handles:
        - Discrete months: "18 months months", "24 months"
        - Month ranges: "12-24 months months", "3-6 months", "24 to 36 months"
        - The synthetic duplicated artifact: "months months"
    """
    if not raw_text:
        return None, None

    cleaned = raw_text.strip()
    # Strip redundant "months months" or "months" tokens
    cleaned = re.sub(r"\bmonths?\b", "", cleaned, flags=re.IGNORECASE).strip()

    # Range pattern: e.g. "12-24", "12 - 24", "12 to 24"
    range_match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(?:-|to)\s*([0-9]+(?:\.[0-9]+)?)", cleaned, re.IGNORECASE)
    if range_match:
        try:
            t_min = float(range_match.group(1))
            t_max = float(range_match.group(2))
            return t_min, t_max
        except (ValueError, TypeError):
            return None, None

    # Single value pattern: e.g. "18", "24"
    single_match = re.search(r"([0-9]+(?:\.[0-9]+)?)", cleaned)
    if single_match:
        try:
            val = float(single_match.group(1))
            return val, val
        except (ValueError, TypeError):
            return None, None

    return None, None


def normalize_risk_label(raw_text: str) -> Optional[str]:
    """
    Normalizes risk classifications to canonical set.

    Maps:
        - "Moderately High" -> "Moderate-High" (supported by dataset pattern)
        - Canonical: "Low", "Low to Moderate", "Moderate", "Moderate-High", "High"
    """
    if not raw_text:
        return None

    cleaned = raw_text.strip()

    # Exact or case-insensitive matching
    lower = cleaned.lower()
    if lower in ("moderately high", "moderate-high", "moderate to high"):
        return "Moderate-High"
    if lower in ("low to moderate", "low-moderate"):
        return "Low to Moderate"
    if lower == "low":
        return "Low"
    if lower == "moderate":
        return "Moderate"
    if lower == "high":
        return "High"

    # If already canonical
    if cleaned in CANONICAL_RISK_LEVELS:
        return cleaned

    return cleaned


def parse_return_info(
    raw_text: str,
) -> Tuple[Optional[float], Optional[float], str]:
    """
    Parses return string into (expected_return_min_pct, expected_return_max_pct, return_type).

    Supported return types:
        - "indicative": single fixed percentage e.g. "9.2% p.a."
        - "range": percentage interval e.g. "14-18% p.a."
        - "market-linked": non-numeric or variable e.g. "Variable / market-linked."
    """
    if not raw_text:
        return None, None, "unknown"

    cleaned = raw_text.strip()

    # Market-linked / variable detection
    if re.search(r"\b(?:variable|market[-\s]linked)\b", cleaned, re.IGNORECASE):
        return None, None, "market-linked"

    # Range pattern: e.g. "14-18% p.a.", "10.1-11% p.a.", "9.8 to 12.2%"
    range_match = re.search(
        r"([0-9]+(?:\.[0-9]+)?)\s*(?:-|to)\s*([0-9]+(?:\.[0-9]+)?)\s*%",
        cleaned,
        re.IGNORECASE,
    )
    if range_match:
        try:
            r_min = float(range_match.group(1))
            r_max = float(range_match.group(2))
            return r_min, r_max, "range"
        except (ValueError, TypeError):
            pass

    # Single percentage pattern: e.g. "9.2% p.a.", "8% p.a."
    single_match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*%", cleaned, re.IGNORECASE)
    if single_match:
        try:
            val = float(single_match.group(1))
            return val, val, "indicative"
        except (ValueError, TypeError):
            pass

    return None, None, "unknown"


def calculate_confidence(record: Dict[str, Any], is_valid: bool) -> float:
    """
    Computes extraction confidence score between 0.0 and 1.0 based on field completeness,
    type integrity, and schema validation.
    """
    score = 0.0

    # Header components: 0.25 (0.0625 each)
    if record.get("opportunity_id"):
        score += 0.0625
    if record.get("name"):
        score += 0.0625
    if record.get("provider"):
        score += 0.0625
    if record.get("category"):
        score += 0.0625

    # Investment amount: 0.25
    min_inv = record.get("minimum_investment_inr")
    if isinstance(min_inv, (int, float)) and min_inv > 0:
        score += 0.25

    # Tenure: 0.20
    t_min = record.get("tenure_min_months")
    t_max = record.get("tenure_max_months")
    if t_min is not None and t_max is not None and t_max >= t_min > 0:
        score += 0.20

    # Risk: 0.15
    if record.get("risk") in CANONICAL_RISK_LEVELS:
        score += 0.15

    # Return information: 0.15
    ret_type = record.get("return_type")
    if ret_type in VALID_RETURN_TYPES:
        score += 0.15

    # If schema validation fails, penalize heavily
    if not is_valid:
        score = max(0.0, score - 0.50)

    return round(score, 2)


class OpportunityExtractor:
    """
    Robust modular extractor that processes unstructured opportunity text files
    into standardized, validated Opportunity records matching data/schema.json.
    """

    def __init__(self, schema_path: str = "data/schema.json"):
        self.schema_path = schema_path

    def extract_from_text(
        self, text: str, source_document: str = "unknown"
    ) -> Dict[str, Any]:
        """
        Parses a single opportunity document text into a validated dictionary record.
        """
        lines = [line.strip() for line in text.splitlines() if line.strip()]

        # 1. Header parsing (Lines 1-4)
        opp_id = lines[0] if len(lines) > 0 else ""
        name = lines[1] if len(lines) > 1 else ""

        provider = ""
        category = ""
        body_start_idx = 2

        for i, line in enumerate(lines[2:], start=2):
            if re.match(r"^Provider:\s*", line, re.IGNORECASE):
                provider = re.sub(r"^Provider:\s*", "", line, flags=re.IGNORECASE).strip()
                body_start_idx = max(body_start_idx, i + 1)
            elif re.match(r"^Category:\s*", line, re.IGNORECASE):
                category = re.sub(r"^Category:\s*", "", line, flags=re.IGNORECASE).strip()
                body_start_idx = max(body_start_idx, i + 1)
            else:
                # Reached body text
                break

        body_text = " ".join(lines[body_start_idx:]) if len(lines) > body_start_idx else ""

        # 2. Body parsing across the 4 template variants
        # A. Investment Amount: handles "Minimum investment is", "Entry ticket:",
        #    "Investors may participate from", "Ticket size starts at"
        amt_match = re.search(
            r"(?:Minimum investment is|Entry ticket:|Investors may participate from|Ticket size starts at)\s+(.*?)(?:;|\.\s+[A-Z]|$)",
            body_text,
            re.IGNORECASE,
        )
        raw_amt = amt_match.group(1).strip().rstrip(".") if amt_match else ""
        minimum_investment_inr = parse_investment_amount(raw_amt)

        # B. Tenure: handles "tenure", "Intended holding period:",
        #    "Suggested duration is", "Maturity/holding period:"
        ten_match = re.search(
            r"(?:tenure|Intended holding period:|Suggested duration is|Maturity/holding period:)\s+(.*?)(?:;|\.\s+[A-Z]|$)",
            body_text,
            re.IGNORECASE,
        )
        raw_ten = ten_match.group(1).strip().rstrip(".") if ten_match else ""
        tenure_min_months, tenure_max_months = parse_tenure_months(raw_ten)

        # C. Risk: handles "risk", "Risk classification:",
        #    "This opportunity is classified as", "Risk:"
        risk_match = re.search(
            r"(?:risk classification:|This opportunity is classified as|risk:|risk)\s+(.*?)(?:;|\.\s+[A-Z]|$)",
            body_text,
            re.IGNORECASE,
        )
        raw_risk = risk_match.group(1).strip().rstrip(".") if risk_match else ""
        risk = normalize_risk_label(raw_risk)

        # D. Return: handles "Published return information:", "Return information:",
        #    "Return reference:", "Stated return information:"
        ret_match = re.search(
            r"(?:Published return information:|Return information:|Return reference:|Stated return information:)\s+(.*?)(?:\.\s+Returns are not guaranteed|\.?$)",
            body_text,
            re.IGNORECASE,
        )
        raw_ret = ret_match.group(1).strip() if ret_match else ""
        exp_ret_min, exp_ret_max, ret_type = parse_return_info(raw_ret)

        # Build initial record
        record: Dict[str, Any] = {
            "opportunity_id": opp_id,
            "name": name,
            "provider": provider,
            "category": category,
            "minimum_investment_inr": minimum_investment_inr,
            "tenure_min_months": tenure_min_months,
            "tenure_max_months": tenure_max_months,
            "risk": risk,
            "expected_return_min_pct": exp_ret_min,
            "expected_return_max_pct": exp_ret_max,
            "return_type": ret_type,
            "source_document": source_document,
            "extraction_confidence": 0.0,
        }

        # Validate against schema
        is_valid, errors = validate_opportunity_record(record)

        # Compute dynamic extraction confidence
        record["extraction_confidence"] = calculate_confidence(record, is_valid)

        return record

    def extract_from_file(self, file_path: str) -> Dict[str, Any]:
        """Reads a file and extracts the normalized record."""
        path = Path(file_path)
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        return self.extract_from_text(content, source_document=path.name)

    def extract_all(self, directory_path: str) -> List[Dict[str, Any]]:
        """Processes all opportunity files in a given directory sorted by filename."""
        dir_path = Path(directory_path)
        files = sorted(dir_path.glob("OPP*.txt"))
        records = []
        for file in files:
            records.append(self.extract_from_file(str(file)))
        return records
