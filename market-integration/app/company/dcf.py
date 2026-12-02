"""
The stock page's DCF view, behind GET /dcf/{symbol}: an earnings
discounted cash flow valuation of one share.

**Why earnings.** The company files hold revenue, net income, EPS,
dividends per share and book value, but no cash flow statement: no
operating cash flow, capex, debt or cash. So EPS stands in for free cash
flow to equity per share. That assumes every cedi of earnings could be
paid out, which flatters companies that must reinvest heavily to grow;
the view says so.

**The model.** Two stages, per share, in cedis:

  1. `years` explicit years: EPS grows at `growth` a year from the
     latest fiscal year's EPS, each year discounted at `discount_rate`.
  2. A terminal value at the end of year `years`, growing at
     `terminal_growth` for ever (Gordon growth):
         EPS_N x (1 + terminal_growth) / (discount_rate - terminal_growth)
     discounted back the same `years`.

  value per share = sum of (1) + discounted (2)
  upside          = value / price - 1

**Defaults**, each of which the caller can override:

  discount_rate    cost of equity = risk-free rate + equity risk premium.
                   The risk-free rate is the GoG curve's 10-year yield,
                   read off the Svensson curve fitted for /spreads
                   (app/analytics/spreads.py), so stale Old GoG closes
                   don't move it. The premium is EQUITY_RISK_PREMIUM:
                   Ghana's country risk is already in a cedi government
                   yield, so it is a mature-market premium.
  growth           EPS's compound annual growth over up to
                   GROWTH_LOOKBACK_YEARS, from the earliest positive EPS
                   in that window to the latest, held within
                   GROWTH_FLOOR..GROWTH_CAP: one recovery year after a
                   loss would otherwise project 100%+ growth for years.
  terminal_growth  TERMINAL_GROWTH, a long-run nominal cedi growth rate.
  years            EXPLICIT_YEARS.

Only GHS financials are valued (a USD or AUD reporter gets no value
rather than a mixed-currency one), and a loss-making latest year gets
none either: a perpetuity of losses isn't a valuation. Rates are in
percent, as everywhere else in the app.
"""

from datetime import date, datetime
from typing import Optional, Sequence

from app.analytics.spreads import FIT_SEGMENTS, MIN_FIT_POINTS, fit_svensson
from app.company.figures import QUOTE_CURRENCY, _figure, _latest_with, _missing
from app.models.company import Company, FinancialYear
from app.models.fixed_income import GovernmentYieldCurve

RISK_FREE_TENOR_YEARS = 10
EQUITY_RISK_PREMIUM = 6.0
TERMINAL_GROWTH = 8.0
EXPLICIT_YEARS = 5
GROWTH_LOOKBACK_YEARS = 5
GROWTH_FLOOR = 0.0
GROWTH_CAP = 25.0
MAX_YEARS = 15
# The sensitivity grid: discount rate down the side, terminal growth
# across, each this many percentage points apart around the base case.
SENSITIVITY_STEPS = (-2, -1, 0, 1, 2)
SENSITIVITY_STEP = 1.0
# The view warns when the terminal value is more than this share of
# the value: the answer is then mostly the perpetuity assumption.
TERMINAL_SHARE_WARNING = 75.0


def risk_free_rate(curve: Optional[GovernmentYieldCurve]) -> dict:
    """The GoG curve's RISK_FREE_TENOR_YEARS yield from the fitted
    Svensson curve, as a figure with the curve's session date. Null,
    with a reason, if there's no curve or too few points to fit."""
    formula = f"GoG yield at {RISK_FREE_TENOR_YEARS} years, fitted Svensson curve"
    if curve is None:
        return {**_figure(None, formula, "no yield curve"), "curve_date": None}
    points = [(p.tenor_years, p.yield_) for p in curve.points if p.segment in FIT_SEGMENTS]
    if len(points) < MIN_FIT_POINTS:
        return {**_figure(None, formula, "too few curve points to fit"), "curve_date": curve.date.isoformat()}
    try:
        fit = fit_svensson(points)
    except (ValueError, ArithmeticError):
        return {**_figure(None, formula, "the curve could not be fitted"), "curve_date": curve.date.isoformat()}
    return {
        **_figure(fit.yield_at(RISK_FREE_TENOR_YEARS), formula, None, curve=curve.as_of),
        "curve_date": curve.date.isoformat(),
    }


def eps_growth(financials: Sequence[FinancialYear]) -> dict:
    """Historical EPS growth, and the default growth it gives: compound
    annual growth from the earliest positive EPS in the
    GROWTH_LOOKBACK_YEARS before the latest year to the latest year
    (`historical`), held within GROWTH_FLOOR..GROWTH_CAP (`value`).
    Growth from a loss isn't defined, so loss years can't start it; with
    no usable span the default is GROWTH_FLOOR."""
    formula = "(latest / earliest positive EPS) ^ (1 / years) - 1, held within " \
              f"{GROWTH_FLOOR:g}%..{GROWTH_CAP:g}%"
    years = sorted((f for f in financials if f.currency == QUOTE_CURRENCY and f.eps.value is not None),
                   key=lambda f: f.fiscal_year)
    end = years[-1] if years else None
    start = next((f for f in years if end and 0 < end.fiscal_year - f.fiscal_year <= GROWTH_LOOKBACK_YEARS
                  and f.eps.value > 0), None)
    if end is None or start is None or end.eps.value <= 0:
        reason = "no positive EPS to grow from" if end is not None else "no EPS recorded"
        return {**_figure(GROWTH_FLOOR, formula), "historical": None, "historical_reason": reason,
                "from_year": None, "to_year": None, "capped": False}
    span = end.fiscal_year - start.fiscal_year
    historical = ((end.eps.value / start.eps.value) ** (1 / span) - 1) * 100
    held = min(max(historical, GROWTH_FLOOR), GROWTH_CAP)
    return {
        **_figure(held, formula, None, from_eps=start.eps.as_of, to_eps=end.eps.as_of),
        "historical": round(historical, 4), "historical_reason": None,
        "from_year": start.fiscal_year, "to_year": end.fiscal_year,
        "capped": held != historical,
    }


def value_per_share(eps: float, discount_rate: float, growth: float,
                    terminal_growth: float, years: int) -> dict:
    """The two-stage value of one share from `eps` (rates in percent).
    Needs terminal_growth < discount_rate, or the perpetuity has no
    finite value."""
    if terminal_growth >= discount_rate:
        raise ValueError("terminal growth must be below the discount rate")
    r, g, gt = discount_rate / 100, growth / 100, terminal_growth / 100
    projections, explicit = [], 0.0
    for t in range(1, years + 1):
        flow = eps * (1 + g) ** t
        factor = 1 / (1 + r) ** t
        explicit += flow * factor
        projections.append({"year": t, "eps": round(flow, 6), "discount_factor": round(factor, 6),
                            "present_value": round(flow * factor, 6)})
    last = eps * (1 + g) ** years
    terminal = last * (1 + gt) / (r - gt)
    terminal_pv = terminal / (1 + r) ** years
    value = explicit + terminal_pv
    return {
        "projections": projections,
        "explicit_present_value": round(explicit, 6),
        "terminal": {
            "value": round(terminal, 6),
            "present_value": round(terminal_pv, 6),
            "share_of_value": round(terminal_pv / value * 100, 2) if value > 0 else None,
        },
        "value": round(value, 6),
    }


def sensitivity(eps: float, discount_rate: float, growth: float,
                terminal_growth: float, years: int) -> dict:
    """Value per share around the base case: discount rates down the
    side, terminal growths across. A cell whose terminal growth isn't
    below its discount rate is null."""
    rates = [round(discount_rate + s * SENSITIVITY_STEP, 4) for s in SENSITIVITY_STEPS]
    growths = [round(terminal_growth + s * SENSITIVITY_STEP, 4) for s in SENSITIVITY_STEPS]
    values = [[round(value_per_share(eps, r, growth, gt, years)["value"], 4) if gt < r else None
               for gt in growths] for r in rates]
    return {"discount_rates": rates, "terminal_growths": growths, "values": values}


def dcf(
    company: Optional[Company],
    price: Optional[float],
    priced_at: Optional["date | datetime"],
    price_basis: str,
    risk_free: dict,
    *,
    equity_risk_premium: Optional[float] = None,
    discount_rate: Optional[float] = None,
    growth: Optional[float] = None,
    terminal_growth: Optional[float] = None,
    years: Optional[int] = None,
) -> dict:
    """The whole DCF view. Overrides left as None take the defaults (see
    the module docstring); `assumptions` says which were overridden.
    `value` and everything derived from it are null, with `reason`, when
    there's nothing to value. Raises ValueError for assumptions that
    don't make a valuation (terminal growth at or above the discount
    rate, years out of range)."""
    financials = list(company.financials) if company else []
    if years is not None and not 1 <= years <= MAX_YEARS:
        raise ValueError(f"years must be between 1 and {MAX_YEARS}")

    erp = EQUITY_RISK_PREMIUM if equity_risk_premium is None else equity_risk_premium
    rf = risk_free["value"]
    if discount_rate is not None:
        rate, rate_reason = discount_rate, None
    elif rf is not None:
        rate, rate_reason = rf + erp, None
    else:
        rate, rate_reason = None, f"{risk_free['reason']}: set a discount rate"
    history = eps_growth(financials)
    g = history["value"] if growth is None else growth
    gt = TERMINAL_GROWTH if terminal_growth is None else terminal_growth
    n = EXPLICIT_YEARS if years is None else years
    if rate is not None and gt >= rate:
        raise ValueError(f"terminal growth ({gt:g}%) must be below the discount rate ({rate:g}%)")

    eps_year = _latest_with(financials, "eps")
    eps = eps_year.eps.value if eps_year else None
    if eps is None:
        reason = _missing("eps", financials)
    elif eps <= 0:
        reason = "negative earnings"
    else:
        reason = rate_reason

    assumptions = {
        "risk_free_rate": risk_free,
        "equity_risk_premium": {"value": erp, "default": EQUITY_RISK_PREMIUM,
                                "overridden": equity_risk_premium is not None},
        "discount_rate": {
            "value": None if rate is None else round(rate, 4),
            "formula": "risk-free rate + equity risk premium",
            "overridden": discount_rate is not None,
        },
        "growth": {**history, "value": round(g, 4), "default": history["value"], "overridden": growth is not None},
        "terminal_growth": {"value": gt, "default": TERMINAL_GROWTH, "overridden": terminal_growth is not None},
        "years": {"value": n, "default": EXPLICIT_YEARS, "max": MAX_YEARS, "overridden": years is not None},
    }
    out = {
        "currency": QUOTE_CURRENCY,
        "method": "earnings DCF: EPS stands in for free cash flow to equity per share",
        "price": _figure(price, price_basis, "no price", price=priced_at),
        "base": {
            "fiscal_year": eps_year.fiscal_year if eps_year else None,
            "eps": eps,
            "source": eps_year.eps.source if eps_year else None,
            "as_of": eps_year.eps.as_of.isoformat() if eps_year else None,
        },
        "assumptions": assumptions,
        "value": None, "upside": None, "reason": reason,
        "projections": [], "explicit_present_value": None,
        "terminal": None, "terminal_share_warning": False, "sensitivity": None,
    }
    if reason is not None:
        return out

    result = value_per_share(eps, rate, g, gt, n)
    share = result["terminal"]["share_of_value"]
    out.update(
        projections=result["projections"],
        explicit_present_value=result["explicit_present_value"],
        terminal=result["terminal"],
        terminal_share_warning=share is not None and share > TERMINAL_SHARE_WARNING,
        value=round(result["value"], 4),
        upside=round((result["value"] / price - 1) * 100, 2) if price else None,
        sensitivity=sensitivity(eps, rate, g, gt, n),
    )
    return out
