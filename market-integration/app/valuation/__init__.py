"""
The FCF and WACC valuation behind /valuation/{symbol} (#102): fair value
per share from five years of free cash flow to the firm plus a terminal
value, discounted at the WACC, next to the market price. Formulas,
inputs and conventions are in docs/valuation.md.

Every input comes back as {value, formula, inputs_as_of, reason} with
the `source` the page shows under it, its `default` and whether the user
`overridden` it (POST /valuation/{symbol}). The fair value is null, with
a `reason`, whenever an input is missing or the inputs don't value:

  - `missing` names the company-file figures the latest GHS year lacks
    (free cash flow, total debt, cash). The stock page then falls back
    to the earnings DCF (app/company/dcf.py).
  - A USD (or other non-GHS) reporter gets null rather than a
    mixed-currency value, as the figures elsewhere do.
  - WACC at or below terminal growth: the perpetuity has no finite value.

Defaults shared with the earnings DCF (the risk-free rate off the fitted
GoG curve, the equity risk premium, the growth from EPS history and the
terminal growth) are imported from it, so the two views never disagree
about them.
"""

from datetime import date, datetime
from typing import Optional

from app.company.dcf import EQUITY_RISK_PREMIUM, TERMINAL_GROWTH, eps_growth
from app.company.figures import QUOTE_CURRENCY, _figure, _missing
from app.models.company import Company, FinancialYear
from app.models.valuation import ValuationOverrides
from app.valuation import wacc as w
from app.valuation.dcf import enterprise_value, per_share, sensitivity

EXPLICIT_YEARS = 5
# Ghana's standard corporate income tax rate (Income Tax Act, 2015
# (Act 896), First Schedule). Some sectors pay other rates; override it.
TAX_RATE = 25.0
# The company-file figures the model can't run without. Missing any of
# them means the company has no cash flow data yet, not a bad input.
CASH_FLOW_FIELDS = ("free_cash_flow", "total_debt", "cash")
MRP_SOURCE = "Open decision: no agreed source yet"


def _input(fig: dict, default: Optional[float], override: Optional[float], source: str, **extra) -> dict:
    """An input figure, with the user's override (if any) in place of
    its default."""
    out = {**fig, **extra, "source": source, "default": default, "overridden": override is not None}
    if override is not None:
        out.update(value=override, reason=None)
    return out


def _year(financials: list[FinancialYear], fiscal_year: int) -> Optional[FinancialYear]:
    return next((f for f in financials if f.fiscal_year == fiscal_year and f.currency == QUOTE_CURRENCY), None)


def base_year(financials: list[FinancialYear]) -> Optional[FinancialYear]:
    """The year the projection starts from: the latest GHS year with free
    cash flow. None means the company can't be valued yet."""
    ghs = [f for f in financials if f.currency == QUOTE_CURRENCY and f.free_cash_flow.value is not None]
    return max(ghs, key=lambda f: f.fiscal_year) if ghs else None


def valuation(
    company: Optional[Company],
    price: Optional[float],
    priced_at: Optional["date | datetime"],
    price_basis: str,
    risk_free: dict,
    beta: dict,
    overrides: ValuationOverrides = ValuationOverrides(),
) -> dict:
    o = overrides
    financials = list(company.financials) if company else []
    shares_field = company.profile.shares_outstanding if company else None
    shares = shares_field.value if shares_field else None

    # ---- company-file figures, all from the latest GHS year with FCF
    base = base_year(financials)
    if base is None:
        missing = list(CASH_FLOW_FIELDS)
        base_reason = _missing("free_cash_flow", financials)
    else:
        missing = [f for f in CASH_FLOW_FIELDS if getattr(base, f).value is None]
        base_reason = f"no {missing[0].replace('_', ' ')} recorded for FY{base.fiscal_year}" if missing else None
    fcf = base.free_cash_flow.value if base else None
    debt = base.total_debt.value if base else None
    cash = base.cash.value if base else None
    net_cash = None if debt is None or cash is None else cash - debt

    # ---- cost of equity
    rf = _input(risk_free, risk_free["value"], o.risk_free_rate,
                f"GoG yield at 10 years, fitted curve of {risk_free.get('curve_date') or 'n/a'}")
    if beta["value"] is not None:
        beta_source = f"Daily returns vs {beta['index']}, {beta['observations']} obs, R² {beta['r_squared']}"
    else:
        beta_source = f"Daily returns vs {beta['index']}: {beta['reason']}"
    b = _input(beta, beta["value"], o.beta, beta_source)
    mrp = _input(_figure(EQUITY_RISK_PREMIUM, "mature-market equity risk premium"),
                 EQUITY_RISK_PREMIUM, o.market_risk_premium, MRP_SOURCE, open_decision=True)
    re = None
    if None not in (rf["value"], b["value"]):
        re = w.cost_of_equity(rf["value"], b["value"], mrp["value"])
    cost_of_equity = _figure(re, "risk-free rate + beta x market risk premium",
                             f"{(rf if rf['value'] is None else b)['reason']}: set it")

    # ---- cost of debt, from interest over average debt
    rd_formula = "interest expense / average total debt"
    interest = base.interest_expense if base else None
    prior = _year(financials, base.fiscal_year - 1) if base else None
    prior_debt = prior.total_debt.value if prior else None
    if debt is None:
        rd_fig = _figure(None, rd_formula, "no total debt recorded")
    elif debt == 0:
        rd_fig = _figure(None, rd_formula, "no debt")
    elif interest.value is None:
        rd_fig = _figure(None, rd_formula, f"no interest expense recorded for FY{base.fiscal_year}: set it")
    else:
        rd_fig = _figure(w.cost_of_debt(interest.value, debt, prior_debt), rd_formula, None,
                         interest_expense=interest.as_of, total_debt=base.total_debt.as_of)
    span = f"FY{base.fiscal_year - 1}-{base.fiscal_year}" if prior_debt is not None else \
        (f"FY{base.fiscal_year}" if base else "n/a")
    rd = _input(rd_fig, rd_fig["value"], o.cost_of_debt, f"Interest expense over average debt, {span}")
    tax = _input(_figure(TAX_RATE, "statutory corporate income tax rate"), TAX_RATE, o.tax_rate,
                 "Ghana corporate income tax")

    # ---- capital weights, at market value for equity and book for debt
    cap = price * shares if price is not None and shares else None
    if debt is None:
        we_fig = _figure(None, "market cap / (market cap + total debt)", "no total debt recorded")
    elif cap is None:
        we_fig = _figure(None, "market cap / (market cap + total debt)",
                         ("no price" if price is None else "no shares outstanding recorded") + ": set it")
    else:
        we_fig = _figure(cap / (cap + debt) * 100, "market cap / (market cap + total debt)", None,
                         price=priced_at, total_debt=base.total_debt.as_of)
    we = _input(we_fig, we_fig["value"], o.equity_weight, "Market cap over market cap plus debt")

    # ---- growth
    history = eps_growth(financials)
    if history["historical"] is not None:
        growth_source = f"EPS grew {history['historical']:.1f}% a year, FY{history['from_year']}-FY{history['to_year']}" \
                        + (", held within 0-25%" if history["capped"] else "")
    else:
        growth_source = f"No EPS history ({history['historical_reason']}), so {history['value']:g}%"
    g = _input(history, history["value"], o.growth, growth_source)
    gt = _input(_figure(TERMINAL_GROWTH, "long-run nominal cedi growth"), TERMINAL_GROWTH, o.terminal_growth,
                "Long-run nominal cedi growth")

    # ---- WACC
    wacc_value, wacc_reason = None, None
    weight = we["value"]
    for fig in (cost_of_equity, we):
        if fig["value"] is None:
            wacc_reason = fig["reason"]
            break
    else:
        if weight < 100 and rd["value"] is None:
            wacc_reason = rd["reason"]
        else:
            wacc_value = w.wacc(weight, re, rd["value"], tax["value"])
    wacc = _figure(wacc_value, "E/(E+D) x re + D/(E+D) x rd x (1 - t)", wacc_reason)

    # ---- the valuation
    if base_reason:
        reason = base_reason
    elif not shares:
        reason = "no shares outstanding recorded"
    elif wacc_value is None:
        reason = wacc_reason
    elif gt["value"] >= wacc_value:
        reason = f"WACC ({wacc_value:.2f}%) must be above terminal growth ({gt['value']:g}%)"
    else:
        reason = None

    out = {
        "currency": QUOTE_CURRENCY,
        "method": "free cash flow to the firm, discounted at the WACC",
        "price": _figure(price, price_basis, "no price", price=priced_at),
        "base": {
            "fiscal_year": base.fiscal_year if base else None,
            "free_cash_flow": fcf, "total_debt": debt, "cash": cash, "net_cash": net_cash,
            "shares_outstanding": shares,
            "sources": {f: getattr(base, f).source for f in CASH_FLOW_FIELDS} if base else {},
            "as_of": base.free_cash_flow.as_of.isoformat() if base else None,
        },
        "missing": missing,
        "inputs": {
            "risk_free_rate": rf, "beta": b, "market_risk_premium": mrp, "cost_of_debt": rd,
            "tax_rate": tax, "equity_weight": we, "growth": g, "terminal_growth": gt,
        },
        "years": EXPLICIT_YEARS,
        "cost_of_equity": cost_of_equity,
        "wacc": wacc,
        "value": None, "upside": None, "reason": reason,
        "projections": [], "explicit_present_value": None, "terminal": None,
        "enterprise_value": None, "equity_value": None, "sensitivity": None,
    }
    if reason is not None:
        return out

    ev = enterprise_value(fcf, wacc_value, g["value"], gt["value"], EXPLICIT_YEARS, base.fiscal_year)
    value = per_share(ev["enterprise_value"], net_cash, shares)
    terminal = ev["terminal"]
    out.update(
        projections=[{**p, "free_cash_flow": round(p["free_cash_flow"], 2),
                      "present_value": round(p["present_value"], 2)} for p in ev["projections"]],
        explicit_present_value=round(ev["explicit_present_value"], 2),
        terminal={**terminal, "value": round(terminal["value"], 2),
                  "present_value": round(terminal["present_value"], 2)},
        enterprise_value=round(ev["enterprise_value"], 2),
        equity_value=round(ev["enterprise_value"] + net_cash, 2),
        value=round(value, 4),
        upside=round((value / price - 1) * 100, 2) if price else None,
        sensitivity=sensitivity(fcf, wacc_value, g["value"], gt["value"], EXPLICIT_YEARS,
                                base.fiscal_year, net_cash, shares),
    )
    return out
