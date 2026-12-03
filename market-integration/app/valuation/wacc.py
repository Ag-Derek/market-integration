"""
The discount rate for the FCF valuation (docs/valuation.md). Rates are
in percent, as everywhere else in the app.

    re   = rf + beta x MRP
    WACC = E/(E+D) x re + D/(E+D) x rd x (1 - t)
"""

from typing import Optional


def cost_of_equity(risk_free_rate: float, beta: float, market_risk_premium: float) -> float:
    return risk_free_rate + beta * market_risk_premium


def cost_of_debt(interest_expense: float, debt: float, prior_debt: Optional[float]) -> float:
    """Interest expense over average debt: the year's opening and closing
    debt when the prior year is recorded, else the closing debt alone."""
    average = debt if prior_debt is None else (debt + prior_debt) / 2
    if average <= 0:
        raise ValueError("no debt to take a cost of debt from")
    return interest_expense / average * 100


def wacc(equity_weight: float, cost_of_equity: float, cost_of_debt: Optional[float], tax_rate: float) -> float:
    """`equity_weight` in percent; debt takes the rest. `cost_of_debt`
    may be None only for an all-equity company."""
    we = equity_weight / 100
    if we < 1 and cost_of_debt is None:
        raise ValueError("a company with debt needs a cost of debt")
    debt_part = 0.0 if we >= 1 else (1 - we) * cost_of_debt * (1 - tax_rate / 100)
    return we * cost_of_equity + debt_part
