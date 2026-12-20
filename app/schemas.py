"""Pydantic v2 request schemas for the Real-Time FinMatch AI REST API."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ConstraintOverrides(BaseModel):
    budget_inr: Optional[int] = Field(default=None, ge=0)
    risk_preference: Optional[str] = None
    tenure_min_months: Optional[float] = Field(default=None, ge=0)
    tenure_max_months: Optional[float] = Field(default=None, ge=0)
    desired_return_pct: Optional[float] = Field(default=None, ge=0)
    requires_guarantee: Optional[bool] = None
    provider: Optional[str] = None
    category: Optional[str] = None


class QueryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)
    mode: str = Field(default="hybrid", pattern="^(hybrid|tfidf|bm25)$")
    market: Optional[str] = Field(default="all")
    weights: Optional[Dict[str, float]] = None
    overrides: Optional[ConstraintOverrides] = None
    budget_stretch_factor: float = Field(default=1.5, ge=1.0, le=3.0)


class CompareRequest(BaseModel):
    opportunity_ids: List[str] = Field(..., min_length=1, max_length=6)


class PortfolioRequest(BaseModel):
    budget_inr: float = Field(..., gt=0, le=1_000_000_000)
    risk_preference: str = Field(default="Moderate")
    tenure_months: Optional[float] = Field(default=24.0, gt=0, le=600)
    max_single_asset_pct: float = Field(default=40.0, ge=15.0, le=100.0)
    min_assets: int = Field(default=3, ge=1, le=8)
    max_assets: int = Field(default=5, ge=1, le=8)
    market: Optional[str] = Field(default="all")
    requires_guarantee: bool = Field(default=False)


class IngestRequest(BaseModel):
    filename: str = Field(default="factsheet.md", min_length=1, max_length=255)
    content: str = Field(..., min_length=1, max_length=2_000_000)


class PdfIngestRequest(BaseModel):
    filename: str = Field(default="factsheet.pdf", min_length=1, max_length=255)
    content_base64: str = Field(..., min_length=10, max_length=15_000_000)


class AddMfRequest(BaseModel):
    scheme_code: int = Field(..., gt=0)
    min_investment_inr: int = Field(default=500, ge=100, le=10_000_000)


class AddTickerRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=24)


class FeedbackRequest(BaseModel):
    opportunity_id: str = Field(..., min_length=1, max_length=48)
    query_text: str = Field(..., min_length=1, max_length=1000)
    rating: int = Field(..., ge=-1, le=1)
    note: str = Field(default="", max_length=500)


class SaveQueryRequest(BaseModel):
    label: str = Field(..., min_length=1, max_length=120)
    query_text: str = Field(..., min_length=1, max_length=1000)
    notes: str = Field(default="", max_length=500)


class RiskProfileRequest(BaseModel):
    horizon: int = Field(default=3, ge=1, le=5)
    loss_tolerance: int = Field(default=3, ge=1, le=5)
    experience: int = Field(default=3, ge=1, le=5)
    income_stability: int = Field(default=3, ge=1, le=5)
    return_goal: int = Field(default=3, ge=1, le=5)
    budget_inr: int = Field(default=200000, ge=1000, le=1_000_000_000)


class GoalPlanRequest(BaseModel):
    goal_name: str = Field(default="Financial Goal", max_length=120)
    target_amount_inr: float = Field(..., ge=1000, le=10_000_000_000)
    current_corpus_inr: float = Field(default=0.0, ge=0, le=10_000_000_000)
    years: int = Field(..., ge=1, le=40)
    expected_return_pct: float = Field(default=10.5, ge=1.0, le=30.0)
    inflation_pct: float = Field(default=6.0, ge=0.0, le=20.0)
    adjust_for_inflation: bool = Field(default=True)


class BacktestRequest(BaseModel):
    opportunity_ids: List[str] = Field(..., min_length=1, max_length=4)
    benchmark_symbol: str = Field(default="NIFTYBEES.NS", max_length=24)
    period: str = Field(default="3y", pattern="^(1y|3y|5y)$")
    initial_amount_inr: float = Field(default=100000.0, ge=1000, le=100_000_000)
    risk_free_rate_pct: float = Field(default=6.5, ge=0.0, le=15.0)


class WatchlistRequest(BaseModel):
    opportunity_id: str = Field(..., min_length=1, max_length=48)
    entry_price: Optional[float] = Field(default=None, gt=0)
    units: float = Field(default=0.0, ge=0)
    note: str = Field(default="", max_length=300)


class AlertRequest(BaseModel):
    opportunity_id: str = Field(..., min_length=1, max_length=48)
    condition: str = Field(..., pattern="^(price_above|price_below|drawdown_above)$")
    threshold: float = Field(..., gt=0)
    note: str = Field(default="", max_length=300)


class TaxEstimateRequest(BaseModel):
    allocations: List[Dict[str, Any]] = Field(..., min_length=1)
    holding_months: int = Field(default=24, ge=1, le=240)
    income_slab_pct: float = Field(default=20.0, ge=0.0, le=42.0)


class CopilotRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=1000)
    history: List[Dict[str, str]] = Field(default_factory=list)


class RegisterRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=1, max_length=128)


class StressTestRequest(BaseModel):
    allocations: List[Dict[str, Any]] = Field(..., min_length=1)


class RebalanceRequest(BaseModel):
    holdings: List[Dict[str, Any]] = Field(..., min_length=1)
    new_cash_inr: float = Field(default=0.0, ge=0.0)
    drift_threshold_pct: float = Field(default=3.0, ge=0.0, le=25.0)


class HoldingsAuditRequest(BaseModel):
    csv_text: str = Field(..., min_length=5, max_length=1_000_000)
    income_slab_pct: float = Field(default=20.0, ge=0.0, le=42.0)
