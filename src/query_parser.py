"""
Natural Language Query Parser.

Converts unstructured user financial queries into structured, normalized
constraints and preferences for candidate retrieval and downstream ranking.
"""

from __future__ import annotations

from typing import Optional, List, Dict, Any, Tuple
from dataclasses import dataclass, field, asdict
import re

CANONICAL_RISK_LEVELS = [
    "Low",
    "Low to Moderate",
    "Moderate",
    "Moderate-High",
    "High",
]

# Known providers present in the 30-document dataset
KNOWN_PROVIDERS = [
    "Northstar Capital",
    "BlueRiver Finance",
    "Cedar Asset Management",
    "Delta Wealth Partners",
    "Evergreen AMC",
    "Falcon Alternative Investments",
    "Greenfield Securities",
    "Harbor Capital",
    "Indus Portfolio Managers",
    "Jupiter FinServe",
    "Kaveri Asset Managers",
    "Lotus Wealth",
    "Meridian Capital Advisors",
    "Nova Investments",
    "Orion Mutual",
    "Pioneer Alternative Credit",
    "Quantum Asset Management",
    "Riverstone Capital",
    "Summit PMS",
    "Terra Finance",
    "Unity Finance",
    "Vertex Capital",
    "Willow Asset Management",
    "Xeno Capital",
    "Yellowstone Finance",
    "Zenith AMC",
    "Aster Credit Partners",
    "Beacon Finance",
    "Cobalt Wealth",
    "Dawn Financial Services",
]

# Known categories present in the dataset
KNOWN_CATEGORIES = [
    "Fixed Income",
    "Structured Credit",
    "Mutual Fund",
    "Equity",
    "Private Credit",
    "Treasury",
    "Alternative Investment",
    "Invoice Financing",
    "Hybrid Fund",
    "Debt",
    "Commodity",
    "Municipal Bonds",
    "Real Estate Debt",
    "Liquid Fund",
    "Infrastructure",
    "Corporate Debt",
    "Venture Debt",
    "Asset Leasing",
    "Government Bonds",
    "Multi Asset",
]

# Word-to-number mapping for conversational expressions
WORD_TO_NUM = {
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "twelve": "12",
    "eighteen": "18",
    "twenty": "20",
    "twenty four": "24",
    "thirty": "30",
    "thirty six": "36",
    "forty eight": "48",
    "sixty": "60",
}


@dataclass
class ParsedQuery:
    """Structured representation of a user's financial requirement."""

    raw_query: str
    budget_inr: Optional[int] = None
    risk_preference: Optional[str] = None
    tenure_target_months: Optional[float] = None
    tenure_min_months: Optional[float] = None
    tenure_max_months: Optional[float] = None
    is_approximate_tenure: bool = False
    desired_return_pct: Optional[float] = None
    return_operator: Optional[str] = None
    requires_guarantee: bool = False
    provider: Optional[str] = None
    is_provider_known: bool = True
    category: Optional[str] = None
    free_text_terms: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def normalize_words_to_digits(text: str) -> str:
    """Replaces number words before units (e.g. 'two years' -> '2 years', 'two lakh' -> '2 lakh')."""
    processed = text
    for word, digit in WORD_TO_NUM.items():
        processed = re.sub(
            rf"\b{word}\b(?=\s+(?:years?|months?|lakh))",
            digit,
            processed,
            flags=re.IGNORECASE,
        )
    return processed


def extract_budget(text: str) -> Optional[int]:
    """
    Extracts budget / available investment amount in INR.

    Handles:
        - "₹2 lakh", "1 lakh", "2.5 lakh", "5 lakh"
        - "₹50,000", "₹80,000", "only ₹10,000", "under ₹1 lakh"
        - "200000 rupees", "200000 rs", "300000"
    """
    # 1a. Crore expressions (e.g. "1 crore", "1.5 cr")
    cr_match = re.search(
        r"(?:₹|Rs\.?|INR)?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:crores?|cr)\b", text, re.IGNORECASE
    )
    if cr_match:
        try:
            return int(float(cr_match.group(1)) * 10_000_000)
        except (ValueError, TypeError):
            pass

    # 1b. Lakh expressions
    lakh_match = re.search(
        r"(?:₹|Rs\.?|INR)?\s*([0-9]+(?:\.[0-9]+)?)\s*lakh", text, re.IGNORECASE
    )
    if lakh_match:
        try:
            return int(float(lakh_match.group(1)) * 100_000)
        except (ValueError, TypeError):
            pass

    # 1c. Shorthand 'k' expressions (e.g. "50k", "₹10k", "25K")
    k_match = re.search(
        r"(?:₹|Rs\.?|INR)?\s*([0-9]+(?:\.[0-9]+)?)\s*k\b", text, re.IGNORECASE
    )
    if k_match:
        try:
            return int(float(k_match.group(1)) * 1_000)
        except (ValueError, TypeError):
            pass

    # 2. Currency symbol + formatted digits (e.g. "₹50,000", "Rs. 25,000")
    curr_match = re.search(r"(?:₹|Rs\.?|INR)\s*([0-9,]+)", text, re.IGNORECASE)
    if curr_match:
        try:
            return int(curr_match.group(1).replace(",", ""))
        except (ValueError, TypeError):
            pass

    # 3. Explicit rupees/rs/inr postfix (e.g. "200000 rupees")
    rupees_match = re.search(
        r"([0-9,]+)\s*(?:rupees|rs|inr)\b", text, re.IGNORECASE
    )
    if rupees_match:
        try:
            return int(rupees_match.group(1).replace(",", ""))
        except (ValueError, TypeError):
            pass

    # 4. Contextual verbs with plain numbers (e.g. "invest 300000", "park 50000")
    context_match = re.search(
        r"(?:invest|budget|have|park|with|for)\s+(?:only\s+)?([0-9,]{4,10})\b",
        text,
        re.IGNORECASE,
    )
    if context_match:
        try:
            return int(context_match.group(1).replace(",", ""))
        except (ValueError, TypeError):
            pass

    # 5. Standalone large numeric token (5+ digits) not followed by % or time units
    standalone_match = re.search(
        r"\b([1-9][0-9]{4,8})\b(?!\s*(?:%|years?|months?|p\.a\.))", text
    )
    if standalone_match:
        try:
            return int(standalone_match.group(1))
        except (ValueError, TypeError):
            pass

    return None


def extract_tenure(
    text: str,
) -> Tuple[Optional[float], Optional[float], Optional[float], bool]:
    """
    Extracts tenure in months: (tenure_target, tenure_min, tenure_max, is_approximate).
    Converts years to months (1 year = 12 months).
    """
    is_approximate = bool(
        re.search(
            r"\b(?:around|about|roughly|approx(?:imately)?|close to)\b",
            text,
            re.IGNORECASE,
        )
    )

    # 1. Year ranges: "3 to 5 years", "2 to 3 years", "2-3 years"
    yr_range = re.search(
        r"([0-9]+(?:\.[0-9]+)?)\s*(?:-|to)\s*([0-9]+(?:\.[0-9]+)?)\s*years?",
        text,
        re.IGNORECASE,
    )
    if yr_range:
        y_min = float(yr_range.group(1))
        y_max = float(yr_range.group(2))
        t_min = y_min * 12.0
        t_max = y_max * 12.0
        t_target = (t_min + t_max) / 2.0
        return t_target, t_min, t_max, is_approximate

    # 2. Month ranges: "6 to 12 months", "3 to 6 months", "3-6 months"
    mo_range = re.search(
        r"([0-9]+(?:\.[0-9]+)?)\s*(?:-|to)\s*([0-9]+(?:\.[0-9]+)?)\s*months?",
        text,
        re.IGNORECASE,
    )
    if mo_range:
        t_min = float(mo_range.group(1))
        t_max = float(mo_range.group(2))
        t_target = (t_min + t_max) / 2.0
        return t_target, t_min, t_max, is_approximate

    # 3. Minimum / open-ended tenure: "at least 3 years", "minimum 2 years"
    at_least_yr = re.search(
        r"(?:at least|minimum of?)\s*([0-9]+(?:\.[0-9]+)?)\s*years?",
        text,
        re.IGNORECASE,
    )
    if at_least_yr:
        t_min = float(at_least_yr.group(1)) * 12.0
        return t_min, t_min, None, False

    at_least_mo = re.search(
        r"(?:at least|minimum of?)\s*([0-9]+(?:\.[0-9]+)?)\s*months?",
        text,
        re.IGNORECASE,
    )
    if at_least_mo:
        t_min = float(at_least_mo.group(1))
        return t_min, t_min, None, False

    # 4. Single year values: "2 years", "1 year" (never match "yearly")
    single_yr = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*years?\b", text, re.IGNORECASE)
    if single_yr:
        y_val = float(single_yr.group(1))
        t_target = y_val * 12.0
        if is_approximate:
            # Tolerant window: e.g. 2 years (24m) -> [18m, 30m]
            t_min = max(3.0, t_target - 6.0)
            t_max = t_target + 6.0
        else:
            t_min = t_target
            t_max = t_target
        return t_target, t_min, t_max, is_approximate

    # 5. Single month values: "18 months", "12 months" (never match "monthly")
    single_mo = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*months?\b", text, re.IGNORECASE)
    if single_mo:
        m_val = float(single_mo.group(1))
        t_target = m_val
        if is_approximate:
            t_min = max(3.0, t_target - 3.0)
            t_max = t_target + 3.0
        else:
            t_min = t_target
            t_max = t_target
        return t_target, t_min, t_max, is_approximate

    return None, None, None, False


def extract_risk_preference(text: str) -> Optional[str]:
    """
    Extracts normalized risk preference.
    Maps:
        - conservative -> Low
        - low / low-risk -> Low
        - low to moderate -> Low to Moderate
        - medium / moderate / medium risk -> Moderate
        - moderate-high / moderately high -> Moderate-High
        - high / high-risk -> High
    """
    if re.search(r"\bconservative\b", text, re.IGNORECASE):
        return "Low"
    if re.search(r"\blow\s*(?:to|-)\s*moderate\b", text, re.IGNORECASE):
        return "Low to Moderate"
    if re.search(
        r"\blow\s*[-–]?\s*risk\b|\blow\b(?!\s+(?:ticket|cost|fee|expense|minimum|min|investment|price|nav|cap|return|growth|yield|lock))",
        text,
        re.IGNORECASE,
    ):
        return "Low"
    if re.search(
        r"\b(?:moderate\s*[-–]?\s*high|moderately\s+high)\b", text, re.IGNORECASE
    ):
        return "Moderate-High"
    if re.search(
        r"\b(?:medium\s*[-–]?\s*risk|moderate\s*[-–]?\s*risk|medium|moderate)\b",
        text,
        re.IGNORECASE,
    ):
        return "Moderate"
    if re.search(
        r"\bhigh\s*[-–]?\s*risk\b|\bhigh\b(?!\s+(?:return|returns|growth|yield|liquidity|dividend|expense|fee|cost|ticket|cap|nav|price|conviction))",
        text,
        re.IGNORECASE,
    ):
        return "High"

    return None


def extract_return_preference(
    text: str, requires_guarantee: bool
) -> Tuple[Optional[float], Optional[str]]:
    """
    Extracts target return percentage and operator (>=, close_to, target).
    """
    # Above / at least: "return above 9%", "over 10%"
    above_match = re.search(
        r"(?:above|over|at least|greater than|>=)\s*([0-9]+(?:\.[0-9]+)?)\s*%",
        text,
        re.IGNORECASE,
    )
    if above_match:
        return float(above_match.group(1)), ">="

    # Close to / approx: "return close to 10%", "around 12%"
    close_match = re.search(
        r"(?:close to|around|approx(?:imately)?)\s*([0-9]+(?:\.[0-9]+)?)\s*%",
        text,
        re.IGNORECASE,
    )
    if close_match:
        return float(close_match.group(1)), "close_to"

    # Any explicit percentage return
    pct_match = re.search(
        r"([0-9]+(?:\.[0-9]+)?)\s*%(?:\s*(?:return|yield|p\.a\.?|guaranteed))?",
        text,
        re.IGNORECASE,
    )
    if pct_match:
        op = ">=" if requires_guarantee else "target"
        return float(pct_match.group(1)), op

    return None, None


def extract_provider(text: str) -> Tuple[Optional[str], bool]:
    """
    Extracts provider and determines if the provider exists in the dataset catalog.
    Returns: (provider_name, is_provider_known)
    """
    # 1. Match known catalog providers
    for kp in KNOWN_PROVIDERS:
        if re.search(rf"\b{re.escape(kp)}\b", text, re.IGNORECASE):
            return kp, True

    # 2. Check for unknown provider entities (e.g. "from Atlantis Capital", "by XYZ Finance")
    unknown_match = re.search(
        r"(?:from|by|at|options from|opportunity from)\s+([A-Z][a-zA-Z0-9]*(?:\s+[A-Z][a-zA-Z0-9]*)*\s+(?:Capital|AMC|Finance|Securities|Wealth|Mutual|PMS|Investments|Credit|Fund|Managers|Partners|Advisors|FinServe))\b",
        text,
    )
    if not unknown_match:
        unknown_match = re.search(
            r"\b([A-Z][a-zA-Z0-9]+\s+(?:Capital|AMC|Finance|Securities|Wealth|Mutual|PMS|Investments|Credit|Fund|Managers|Partners|Advisors|FinServe))\b",
            text,
        )

    if unknown_match:
        cand = unknown_match.group(1).strip()
        # Ignore generic mutual fund category phrases so e.g. "SBI Contra Fund" doesn't trip the guardrail
        generic_phrases = {
            "contra fund", "index fund", "liquid fund", "hybrid fund", "debt fund",
            "mutual fund", "equity fund", "gold fund", "gilt fund", "value fund",
            "balanced fund", "growth fund", "small cap fund", "mid cap fund",
            "large cap fund", "flexi cap fund", "multi cap fund", "tax saver fund",
            "dividend fund", "sector fund", "bluechip fund", "cap fund",
            "best mutual fund", "safe fund", "top fund", "direct fund",
        }
        if cand.lower() in generic_phrases:
            return None, True
        # Check against known
        matched_kp = next(
            (kp for kp in KNOWN_PROVIDERS if kp.lower() == cand.lower()), None
        )
        if matched_kp:
            return matched_kp, True
        return cand, False

    return None, True


def extract_category(text: str) -> Optional[str]:
    """Extracts known investment categories if mentioned in query."""
    for kc in KNOWN_CATEGORIES:
        if re.search(rf"\b{re.escape(kc)}\b", text, re.IGNORECASE):
            return kc
    return None


def extract_free_text_terms(text: str) -> List[str]:
    """Extracts salient non-stopword tokens for lexical retrieval."""
    tokens = re.findall(r"\b[a-zA-Z]{3,}\b", text.lower())
    stopwords = {
        "have",
        "want",
        "prefer",
        "need",
        "something",
        "park",
        "budget",
        "can",
        "stay",
        "invest",
        "invested",
        "looking",
        "for",
        "with",
        "only",
        "about",
        "around",
        "roughly",
        "show",
        "options",
        "find",
        "product",
        "opportunity",
        "fine",
        "and",
        "under",
        "close",
        "from",
        "acceptable",
        "available",
    }
    return [t for t in tokens if t not in stopwords]


def parse_financial_query(query_text: str) -> ParsedQuery:
    """
    Parses natural language financial requirements into structured constraints.
    Preserves unspecified constraints as None.
    """
    if not query_text or not query_text.strip():
        return ParsedQuery(raw_query="")

    normalized_text = normalize_words_to_digits(query_text)

    # 1. Budget
    budget_inr = extract_budget(normalized_text)

    # 2. Tenure
    t_target, t_min, t_max, is_approx = extract_tenure(normalized_text)

    # 3. Risk
    risk_pref = extract_risk_preference(normalized_text)

    # 4. Guarantee
    requires_guarantee = bool(
        re.search(
            r"\b(?:guarantee|guaranteed|assured|guaranteed return|assured return)\b",
            normalized_text,
            re.IGNORECASE,
        )
    )

    # 5. Return
    desired_return, ret_operator = extract_return_preference(
        normalized_text, requires_guarantee
    )

    # 6. Provider
    provider, is_known = extract_provider(query_text)

    # 7. Category
    category = extract_category(normalized_text)

    # 8. Free-text terms
    free_terms = extract_free_text_terms(normalized_text)

    return ParsedQuery(
        raw_query=query_text,
        budget_inr=budget_inr,
        risk_preference=risk_pref,
        tenure_target_months=t_target,
        tenure_min_months=t_min,
        tenure_max_months=t_max,
        is_approximate_tenure=is_approx,
        desired_return_pct=desired_return,
        return_operator=ret_operator,
        requires_guarantee=requires_guarantee,
        provider=provider,
        is_provider_known=is_known,
        category=category,
        free_text_terms=free_terms,
    )
