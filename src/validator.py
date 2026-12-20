"""
Schema Validation Module.

Validates extracted opportunity records strictly against data/schema.json
and domain business rules without external dependencies.
"""

from typing import Dict, Any, List, Tuple
import json
import os

CANONICAL_RISK_LEVELS = {
    "Low",
    "Low to Moderate",
    "Moderate",
    "Moderate-High",
    "High",
}

VALID_RETURN_TYPES = {
    "indicative",
    "range",
    "market-linked",
}

SCHEMA_FIELD_TYPES = {
    "opportunity_id": "string",
    "name": "string",
    "provider": "string",
    "category": "string",
    "minimum_investment_inr": "number",
    "tenure_min_months": "number|null",
    "tenure_max_months": "number|null",
    "risk": "string",
    "expected_return_min_pct": "number|null",
    "expected_return_max_pct": "number|null",
    "return_type": "string",
    "source_document": "string",
    "extraction_confidence": "number",
}


def load_schema(schema_path: str = "data/schema.json") -> Dict[str, str]:
    """Loads schema definition from JSON file."""
    if os.path.exists(schema_path):
        with open(schema_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return SCHEMA_FIELD_TYPES


def validate_opportunity_record(
    record: Dict[str, Any], schema: Dict[str, str] = None
) -> Tuple[bool, List[str]]:
    """
    Validates an opportunity dictionary against schema and business integrity rules.

    Returns:
        (is_valid: bool, errors: List[str])
    """
    if schema is None:
        schema = SCHEMA_FIELD_TYPES

    errors: List[str] = []

    # 1. Key presence & completeness check
    for field, expected_type in schema.items():
        if field not in record:
            errors.append(f"Missing required field: '{field}'")

    if errors:
        return False, errors

    # 2. Type and domain validation
    # opportunity_id
    opp_id = record.get("opportunity_id")
    if not isinstance(opp_id, str) or not opp_id.strip():
        errors.append(f"Field 'opportunity_id' must be a non-empty string, got: {type(opp_id).__name__}")

    # name
    name = record.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append(f"Field 'name' must be a non-empty string, got: {type(name).__name__}")

    # provider
    provider = record.get("provider")
    if not isinstance(provider, str) or not provider.strip():
        errors.append(f"Field 'provider' must be a non-empty string, got: {type(provider).__name__}")

    # category
    category = record.get("category")
    if not isinstance(category, str) or not category.strip():
        errors.append(f"Field 'category' must be a non-empty string, got: {type(category).__name__}")

    # minimum_investment_inr
    min_inv = record.get("minimum_investment_inr")
    if isinstance(min_inv, bool) or not isinstance(min_inv, (int, float)) or min_inv <= 0:
        errors.append(f"Field 'minimum_investment_inr' must be a positive number, got: {min_inv}")

    # tenure_min_months & tenure_max_months
    t_min = record.get("tenure_min_months")
    t_max = record.get("tenure_max_months")

    if t_min is not None and (isinstance(t_min, bool) or not isinstance(t_min, (int, float)) or t_min <= 0):
        errors.append(f"Field 'tenure_min_months' must be a positive number or null, got: {t_min}")

    if t_max is not None and (isinstance(t_max, bool) or not isinstance(t_max, (int, float)) or t_max <= 0):
        errors.append(f"Field 'tenure_max_months' must be a positive number or null, got: {t_max}")

    if t_min is not None and t_max is not None and t_max < t_min:
        errors.append(f"Field 'tenure_max_months' ({t_max}) cannot be less than 'tenure_min_months' ({t_min})")

    # risk
    risk = record.get("risk")
    if not isinstance(risk, str) or risk not in CANONICAL_RISK_LEVELS:
        errors.append(f"Field 'risk' must be one of {sorted(CANONICAL_RISK_LEVELS)}, got: {repr(risk)}")

    # expected_return_min_pct & expected_return_max_pct
    r_min = record.get("expected_return_min_pct")
    r_max = record.get("expected_return_max_pct")

    if r_min is not None and (isinstance(r_min, bool) or not isinstance(r_min, (int, float)) or r_min < 0):
        errors.append(f"Field 'expected_return_min_pct' must be a non-negative number or null, got: {r_min}")

    if r_max is not None and (isinstance(r_max, bool) or not isinstance(r_max, (int, float)) or r_max < 0):
        errors.append(f"Field 'expected_return_max_pct' must be a non-negative number or null, got: {r_max}")

    if r_min is not None and r_max is not None and r_max < r_min:
        errors.append(
            f"Field 'expected_return_max_pct' ({r_max}) cannot be less than 'expected_return_min_pct' ({r_min})"
        )

    # return_type
    ret_type = record.get("return_type")
    if not isinstance(ret_type, str) or ret_type not in VALID_RETURN_TYPES:
        errors.append(f"Field 'return_type' must be one of {sorted(VALID_RETURN_TYPES)}, got: {repr(ret_type)}")

    # source_document
    source_doc = record.get("source_document")
    if not isinstance(source_doc, str) or not source_doc.strip():
        errors.append(f"Field 'source_document' must be a non-empty string, got: {type(source_doc).__name__}")

    # extraction_confidence
    conf = record.get("extraction_confidence")
    if isinstance(conf, bool) or not isinstance(conf, (int, float)) or not (0.0 <= conf <= 1.0):
        errors.append(f"Field 'extraction_confidence' must be a number between 0.0 and 1.0, got: {conf}")

    return (len(errors) == 0, errors)
