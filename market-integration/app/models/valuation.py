"""
The overrides POST /valuation/{symbol} takes (#102): any input of the
FCF valuation the user wants to set instead of its default. Every field
is optional and in percent a year, except beta. A field left out keeps
its default; see app/valuation/ and docs/valuation.md.
"""

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class ValuationOverrides(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    risk_free_rate: Optional[float] = Field(None, ge=0, le=100)
    beta: Optional[float] = Field(None, ge=-5, le=10)
    market_risk_premium: Optional[float] = Field(None, ge=0, le=50)
    cost_of_debt: Optional[float] = Field(None, ge=0, le=100)
    tax_rate: Optional[float] = Field(None, ge=0, lt=100)
    # Equity's share of the capital, E / (E + D); debt takes the rest.
    equity_weight: Optional[float] = Field(None, ge=0, le=100)
    growth: Optional[float] = Field(None, gt=-100, le=100)
    terminal_growth: Optional[float] = Field(None, gt=-100, le=50)
