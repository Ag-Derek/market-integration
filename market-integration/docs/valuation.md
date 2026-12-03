# FCF and WACC valuation: formulas, inputs, conventions

The stock page's DCF view (`#dcf`, command `<SYMBOL> DCF`) values one
share from the company's free cash flow, discounted at its weighted
average cost of capital, and shows the result next to the market price.
It is modelled on Bloomberg's XLTP DCF template. Code: `app/valuation/`;
API: `GET` and `POST /valuation/{symbol}`; panel: `app/static/valuation.js`.

A company whose file has no free cash flow, total debt or cash yet gets
the earnings DCF instead (`app/company/dcf.py`, `/dcf/{symbol}`). The
panel says which figures are missing.

## Formulas

Rates are in percent a year; amounts are in cedis.

```
re          = rf + β · MRP
rd          = interest expense / average total debt
WACC        = E/(E+D) · re + D/(E+D) · rd · (1 − t)

FCF_t       = FCF_0 · (1 + g)^t                      t = 1..5
PV_t        = FCF_t / (1 + WACC)^t
TV          = FCF_5 · (1 + g_T) / (WACC − g_T)
EV          = Σ PV_t + TV / (1 + WACC)^5
equity      = EV + cash − total debt
fair value  = equity / shares outstanding
upside      = fair value / price − 1
```

The sensitivity grid recalculates the fair value at WACC ±1 and ±2
points (rows) against terminal growth ±1 and ±2 points (columns). A cell
where terminal growth isn't below the WACC is blank.

## Inputs and where each comes from

Every input is returned as `{value, formula, inputs_as_of, reason}` with
the `source` the panel shows under it, its `default`, and `overridden`.
`POST /valuation/{symbol}` with any of these fields replaces the default
(`app/models/valuation.py`):

| Input | Default | Source |
|---|---|---|
| `risk_free_rate` | GoG yield at 10 years | The Svensson curve fitted to the GoG bills and bonds (`/spreads`), so a stale Old GoG close doesn't move it. Shared with the earnings DCF |
| `beta` | Regression slope | The stock's daily close-to-close returns on the simulated GSE-CI (`/indices/gse-ci`) over the last year, with R² and the number of observations. Null below 30 days |
| `market_risk_premium` | 6.0% | **Open decision: no agreed source yet** (see below). Shared with the earnings DCF's equity risk premium |
| `cost_of_debt` | Interest expense / average debt | The base year's `interest_expense` over the average of its and the prior year's `total_debt` (the closing debt alone without a prior year). Null for a company with no debt |
| `tax_rate` | 25% | Ghana's standard corporate income tax rate (Act 896, First Schedule). Sectors on other rates should override it |
| `equity_weight` | E / (E + D) | Market cap (price × shares outstanding) over market cap plus book total debt |
| `growth` | EPS CAGR, held within 0–25% | The earnings DCF's default: EPS growth over up to 5 years from the earliest positive year. FCF history is too short and too lumpy to grow from |
| `terminal_growth` | 8.0% | Long-run nominal cedi growth. Shared with the earnings DCF |

The company-file figures, all from the **base year** (the latest fiscal
year with `free_cash_flow` in GHS):

| Field (`FinancialYear`) | Meaning |
|---|---|
| `free_cash_flow` | Free cash flow to the firm: operating cash flow less capital expenditure, with interest paid added back if the cash flow statement classifies it as operating |
| `total_debt` | Borrowings plus lease liabilities at the year end |
| `cash` | Cash and cash equivalents at the year end |
| `interest_expense` | Finance cost on that debt for the year |

Like every company figure, each needs its `source` and `as_of`
(`docs/company-data-sources.md`). `shares_outstanding` comes from the
profile; the price is the session VWAP, else the latest daily close.

## Conventions

- **Cedis only.** A company that reports in USD (AGA) gets a null value
  rather than a mixed-currency one, as the description page's ratios do.
- **Null with a reason, not an error.** WACC at or below terminal growth,
  a missing input or no price gives `value: null` and a `reason`. An
  override can fill most gaps (a missing risk-free rate, beta or cost of
  debt, or an equity weight when there is no price). Overrides out of
  range are a 422.
- **`missing`** lists the cash flow figures the base year lacks. When
  it's non-empty the panel shows the earnings DCF instead.
- Five explicit years, a mid-year convention isn't used, and debt is
  at book value.

## Open decision: the market risk premium

Issue #102 left the MRP source undecided. The panel ships with the
earnings DCF's 6.0% and labels it "Open decision". The argument for a
mature-market premium is that Ghana's country risk is already in the
cedi risk-free rate, so adding a country premium on top would count it
twice. Options the team has to choose between:

1. A mature-market premium (Damodaran's implied US ERP, about 4–5.5%),
   updated yearly. Consistent with a cedi risk-free rate.
2. Damodaran's total equity risk premium for Ghana (mature premium plus
   country risk premium). Double-counts country risk against a cedi
   yield unless rf is swapped for a USD rate plus inflation differential.
3. A historical GSE-CI excess return over 91-day T-bills. Short, noisy
   history, and often negative over Ghana's high-rate years.

Changing it means changing `EQUITY_RISK_PREMIUM` in `app/company/dcf.py`
(both views use it) and `MRP_SOURCE` in `app/valuation/__init__.py`.
