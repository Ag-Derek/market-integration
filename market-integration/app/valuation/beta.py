"""
Beta for the cost of equity: the stock's daily returns regressed on the
GSE-CI's (app/company/performance.py), as a figure with the regression's
R² and number of observations, so the page can say how much to trust it.
"""

from datetime import date
from typing import Sequence

from app.company import performance
from app.company.figures import INDEX_NAME, _figure
from app.company.performance import Day

FORMULA = f"slope of daily returns on the {INDEX_NAME} over the last year: cov / var"


def beta(stock: Sequence[Day], index: Sequence[Day], today: date) -> dict:
    """{value, formula, inputs_as_of, reason} plus `observations`,
    `r_squared` and `index`. Null, with a reason, with fewer than
    MIN_BETA_OBSERVATIONS days traded alongside the index."""
    fit = performance.beta(stock, index, today)
    if fit is None:
        reason = f"fewer than {performance.MIN_BETA_OBSERVATIONS} days of returns alongside the index"
        return {**_figure(None, FORMULA, reason), "observations": None, "r_squared": None, "index": INDEX_NAME}
    return {
        **_figure(fit["value"], FORMULA, None, stock=stock[-1].on, index=index[-1].on),
        "observations": fit["observations"], "r_squared": fit["r_squared"], "index": INDEX_NAME,
    }
