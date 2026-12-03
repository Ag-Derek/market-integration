"""
The free cash flow DCF (docs/valuation.md): `years` of free cash flow to
the firm grown at `growth` from the base year, then a Gordon growth
terminal value at `terminal_growth`, all discounted at the WACC. Rates in
percent; amounts in whatever unit the base FCF is in.

    PV_t        = FCF_0 (1 + g)^t / (1 + WACC)^t
    TV          = FCF_N (1 + g_T) / (WACC - g_T), discounted N years
    EV          = sum PV_t + PV(TV)
    fair value  = (EV + cash - debt) / shares
"""

# The sensitivity grid: WACC down the side, terminal growth across, each
# this many percentage points apart around the base case.
SENSITIVITY_STEPS = (-2, -1, 0, 1, 2)
SENSITIVITY_STEP = 1.0


def enterprise_value(fcf: float, wacc: float, growth: float, terminal_growth: float,
                     years: int, base_year: int) -> dict:
    """Projections, terminal value and enterprise value, unrounded. Raises
    ValueError unless terminal growth is below the WACC: the perpetuity
    then has no finite value."""
    if terminal_growth >= wacc:
        raise ValueError("terminal growth must be below the WACC")
    r, g, gt = wacc / 100, growth / 100, terminal_growth / 100
    projections, explicit = [], 0.0
    for t in range(1, years + 1):
        flow = fcf * (1 + g) ** t
        factor = 1 / (1 + r) ** t
        explicit += flow * factor
        projections.append({"fiscal_year": base_year + t, "free_cash_flow": flow,
                            "discount_factor": round(factor, 6), "present_value": flow * factor})
    terminal = fcf * (1 + g) ** years * (1 + gt) / (r - gt)
    terminal_pv = terminal / (1 + r) ** years
    ev = explicit + terminal_pv
    return {
        "projections": projections,
        "explicit_present_value": explicit,
        "terminal": {
            "value": terminal,
            "discount_factor": round(1 / (1 + r) ** years, 6),
            "present_value": terminal_pv,
            "share_of_enterprise_value": round(terminal_pv / ev * 100, 2) if ev > 0 else None,
        },
        "enterprise_value": ev,
    }


def per_share(enterprise: float, net_cash: float, shares: float) -> float:
    return (enterprise + net_cash) / shares


def sensitivity(fcf: float, wacc: float, growth: float, terminal_growth: float, years: int,
                base_year: int, net_cash: float, shares: float) -> dict:
    """Fair value per share around the base case. A cell whose terminal
    growth isn't below its WACC is null."""
    waccs = [round(wacc + s * SENSITIVITY_STEP, 4) for s in SENSITIVITY_STEPS]
    growths = [round(terminal_growth + s * SENSITIVITY_STEP, 4) for s in SENSITIVITY_STEPS]
    values = [[round(per_share(enterprise_value(fcf, r, growth, gt, years, base_year)["enterprise_value"],
                               net_cash, shares), 4) if gt < r else None
               for gt in growths] for r in waccs]
    return {"waccs": waccs, "terminal_growths": growths, "values": values}
