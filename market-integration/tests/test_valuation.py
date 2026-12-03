"""The FCF and WACC valuation (app/valuation/ and /valuation/{symbol},
#102): a hand-worked case, where each input comes from, overrides, and
the cases that get no value."""

from datetime import date

import pytest

from app.company.dcf import EQUITY_RISK_PREMIUM, TERMINAL_GROWTH
from app.company.performance import Day
from app.models.company import Company, CompanyProfile, FinancialYear, Sourced
from app.models.valuation import ValuationOverrides
from app.valuation import TAX_RATE, valuation
from app.valuation import wacc as w
from app.valuation.beta import beta as regression_beta
from app.valuation.dcf import enterprise_value

AS_OF = date(2026, 3, 31)


def src(value):
    return Sourced(value=value, source="annual report", as_of=AS_OF) if value is not None else Sourced()


def year(fy, currency="GHS", eps=None, fcf=None, debt=None, cash=None, interest=None) -> FinancialYear:
    return FinancialYear(fiscal_year=fy, currency=currency, eps=src(eps), free_cash_flow=src(fcf),
                         total_debt=src(debt), cash=src(cash), interest_expense=src(interest))


def company(*years, shares=10) -> Company:
    return Company(symbol="TEST", profile=CompanyProfile(shares_outstanding=src(shares)), financials=list(years))


def rf(value=15.0) -> dict:
    return {"value": value, "formula": "test", "inputs_as_of": {}, "reason": None if value is not None else "no yield curve",
            "curve_date": "2026-12-01"}


def beta_fig(value=1.2) -> dict:
    return {"value": value, "formula": "test", "inputs_as_of": {}, "reason": None if value is not None else "too few days",
            "observations": 200 if value is not None else None, "r_squared": 0.3, "index": "GSE-CI (simulated)"}


# The hand-worked case: 10 shares at GHS 40 (market cap 400); FY2025 FCF
# 100, debt 200 (100 a year earlier), cash 50, interest 30.
HAND = company(year(2024, debt=100), year(2025, fcf=100, debt=200, cash=50, interest=30))


def hand(**overrides):
    return valuation(HAND, 40.0, AS_OF, "test", rf(15.0), beta_fig(1.2),
                     ValuationOverrides(**{"growth": 10, "terminal_growth": 5, **overrides}))


# ---------------------------------------------------------------- hand-worked

def test_wacc_by_hand():
    out = hand()
    i = out["inputs"]
    # rd = 30 / ((200 + 100) / 2) = 20%; E/(E+D) = 400 / 600.
    assert i["cost_of_debt"]["value"] == pytest.approx(20.0)
    assert i["equity_weight"]["value"] == pytest.approx(66.6667, abs=1e-4)
    # re = 15 + 1.2 x 6 = 22.2%; WACC = 2/3 x 22.2 + 1/3 x 20 x 0.75 = 19.8%.
    assert out["cost_of_equity"]["value"] == pytest.approx(22.2)
    assert out["wacc"]["value"] == pytest.approx(19.8)


def test_fair_value_by_hand():
    out = hand()
    # FCF 100 x 1.1^t over 1.198^t, t = 1..5:
    #   91.8197 + 84.3085 + 77.4122 + 71.0794 + 65.2645 = 389.8844
    # TV = 161.051 x 1.05 / (0.198 - 0.05) = 1142.5916, x 1 / 1.198^5 = 463.0276
    # EV = 852.9120; equity = 852.9120 - 200 + 50 = 702.9120; / 10 shares
    assert [p["present_value"] for p in out["projections"]] == pytest.approx(
        [91.82, 84.31, 77.41, 71.08, 65.26], abs=0.01)
    assert out["explicit_present_value"] == pytest.approx(389.88, abs=0.01)
    assert out["terminal"]["value"] == pytest.approx(1142.59, abs=0.01)
    assert out["terminal"]["present_value"] == pytest.approx(463.03, abs=0.01)
    assert out["enterprise_value"] == pytest.approx(852.91, abs=0.01)
    assert out["equity_value"] == pytest.approx(702.91, abs=0.01)
    assert out["value"] == pytest.approx(70.2912, abs=1e-4)
    assert out["upside"] == pytest.approx(75.73, abs=0.01)
    assert [p["fiscal_year"] for p in out["projections"]] == [2026, 2027, 2028, 2029, 2030]
    assert out["terminal"]["share_of_enterprise_value"] == pytest.approx(463.03 / 852.91 * 100, abs=0.01)


def test_the_sensitivity_grid_centres_on_the_base_case():
    s = hand()["sensitivity"]
    assert s["waccs"] == pytest.approx([17.8, 18.8, 19.8, 20.8, 21.8])
    assert s["terminal_growths"] == [3, 4, 5, 6, 7]
    assert s["values"][2][2] == pytest.approx(70.2912, abs=1e-4)
    # Higher WACC, lower value; higher terminal growth, higher value.
    assert s["values"][0][2] > s["values"][2][2] > s["values"][4][2]
    assert s["values"][2][0] < s["values"][2][2] < s["values"][2][4]


def test_cost_of_debt_without_a_prior_year_uses_closing_debt():
    assert w.cost_of_debt(30, 200, None) == pytest.approx(15.0)
    assert w.cost_of_debt(30, 200, 100) == pytest.approx(20.0)


def test_an_all_equity_company_is_discounted_at_its_cost_of_equity():
    out = valuation(company(year(2025, fcf=100, debt=0, cash=50)), 40.0, AS_OF, "test",
                    rf(15.0), beta_fig(1.0), ValuationOverrides(growth=0, terminal_growth=0))
    assert out["inputs"]["cost_of_debt"]["value"] is None
    assert out["inputs"]["equity_weight"]["value"] == 100
    assert out["wacc"]["value"] == pytest.approx(21.0)
    # No growth: EV = FCF / WACC.
    assert out["value"] == pytest.approx((100 / 0.21 + 50) / 10, rel=1e-6)


# ---------------------------------------------------------------- defaults and sources

def test_every_input_has_a_source_and_says_whether_it_was_overridden():
    out = valuation(HAND, 40.0, AS_OF, "test", rf(15.0), beta_fig(1.2))
    for key, i in out["inputs"].items():
        assert i["source"], key
        assert i["overridden"] is False, key
        assert {"value", "formula", "inputs_as_of", "reason", "default"} <= i.keys(), key
    i = out["inputs"]
    assert i["market_risk_premium"]["value"] == EQUITY_RISK_PREMIUM
    assert i["market_risk_premium"]["open_decision"] is True
    assert i["tax_rate"]["value"] == TAX_RATE
    assert i["terminal_growth"]["value"] == TERMINAL_GROWTH
    assert "R² 0.3" in i["beta"]["source"] and "200 obs" in i["beta"]["source"]
    assert "FY2024-2025" in i["cost_of_debt"]["source"]


def test_overrides_replace_defaults_and_say_so():
    out = hand(risk_free_rate=10, beta=1.0, market_risk_premium=5, equity_weight=100)
    i = out["inputs"]
    assert i["risk_free_rate"]["overridden"] and i["risk_free_rate"]["default"] == 15.0
    assert out["cost_of_equity"]["value"] == pytest.approx(15.0)
    assert out["wacc"]["value"] == pytest.approx(15.0)


def test_an_override_fills_a_missing_input():
    no_curve = valuation(HAND, 40.0, AS_OF, "test", rf(None), beta_fig(1.2), ValuationOverrides(growth=10))
    assert no_curve["value"] is None and "no yield curve" in no_curve["reason"]
    filled = valuation(HAND, 40.0, AS_OF, "test", rf(None), beta_fig(1.2),
                       ValuationOverrides(growth=10, terminal_growth=5, risk_free_rate=15))
    assert filled["value"] == pytest.approx(70.2912, abs=1e-4)


# ---------------------------------------------------------------- no value

def test_a_usd_reporter_gets_null():
    usd = company(year(2025, currency="USD", fcf=100, debt=200, cash=50, interest=30))
    out = valuation(usd, 40.0, AS_OF, "test", rf(), beta_fig())
    assert out["value"] is None and out["upside"] is None
    assert out["reason"] == "free cash flow only reported in another currency"
    assert out["missing"] == ["free_cash_flow", "total_debt", "cash"]


def test_wacc_at_or_below_terminal_growth_gives_null_with_a_reason():
    out = hand(terminal_growth=20)
    assert out["value"] is None and out["sensitivity"] is None
    assert out["reason"] == "WACC (19.80%) must be above terminal growth (20%)"
    assert hand(terminal_growth=25)["value"] is None
    with pytest.raises(ValueError):
        enterprise_value(100, 10, 5, 10, 5, 2025)


def test_no_cash_flow_data_names_what_is_missing():
    out = valuation(company(year(2025, eps=0.5)), 40.0, AS_OF, "test", rf(), beta_fig())
    assert out["value"] is None and out["reason"] == "no free cash flow recorded"
    assert out["missing"] == ["free_cash_flow", "total_debt", "cash"]
    partial = valuation(company(year(2025, fcf=100, debt=10)), 40.0, AS_OF, "test", rf(), beta_fig())
    assert partial["missing"] == ["cash"] and partial["reason"] == "no cash recorded for FY2025"


def test_debt_without_interest_asks_for_a_cost_of_debt():
    c = company(year(2025, fcf=100, debt=200, cash=50))
    out = valuation(c, 40.0, AS_OF, "test", rf(), beta_fig(), ValuationOverrides(growth=10, terminal_growth=5))
    assert out["missing"] == [] and out["value"] is None
    assert out["reason"] == "no interest expense recorded for FY2025: set it"
    out = valuation(c, 40.0, AS_OF, "test", rf(), beta_fig(),
                    ValuationOverrides(growth=10, terminal_growth=5, cost_of_debt=15))
    assert out["value"] is not None


def test_no_price_needs_an_equity_weight():
    out = valuation(HAND, None, None, "no price", rf(), beta_fig(), ValuationOverrides(growth=10, terminal_growth=5))
    assert out["value"] is None and out["reason"] == "no price: set it"
    out = valuation(HAND, None, None, "no price", rf(), beta_fig(),
                    ValuationOverrides(growth=10, terminal_growth=5, equity_weight=80))
    assert out["value"] is not None and out["upside"] is None


def test_beta_carries_r_squared_and_observations():
    import random
    from datetime import timedelta
    rng = random.Random(3)
    start = date(2026, 1, 1)
    index, stock = [100.0], [50.0]
    for _ in range(80):
        r = rng.gauss(0, 0.01)
        index.append(index[-1] * (1 + r))
        stock.append(stock[-1] * (1 + 0.8 * r + rng.gauss(0, 0.005)))
    to_days = lambda xs: [Day(on=start + timedelta(days=n), close=x, high=x, low=x, volume=1) for n, x in enumerate(xs)]
    b = regression_beta(to_days(stock), to_days(index), start + timedelta(days=80))
    assert b["value"] == pytest.approx(0.8, abs=0.1)
    assert b["observations"] == 80 and 0 < b["r_squared"] < 1
    short = regression_beta(to_days(stock[:10]), to_days(index[:10]), start + timedelta(days=10))
    assert short["value"] is None and "fewer than 30 days" in short["reason"]


@pytest.mark.parametrize("bad", [{"tax_rate": 100}, {"beta": 20}, {"equity_weight": 101}, {"wacc": 10}])
def test_overrides_out_of_range_are_rejected(bad):
    with pytest.raises(ValueError):
        ValuationOverrides(**bad)


# ---------------------------------------------------------------- API
# `client` is the session-wide running app from conftest.py.

def test_valuation_api_without_cash_flow_data_says_what_is_missing(client):
    body = client.get("/valuation/mtngh").json()
    assert body["symbol"] == "MTNGH" and body["currency"] == "GHS"
    assert body["missing"] == ["free_cash_flow", "total_debt", "cash"]
    assert body["value"] is None and body["reason"] == "no free cash flow recorded"
    # The inputs that don't need the company's cash flows are still there.
    assert body["inputs"]["risk_free_rate"]["value"] is not None
    assert body["inputs"]["beta"]["value"] is not None
    assert body["price"]["value"] > 0


def test_valuation_api_post_takes_overrides(client):
    body = client.post("/valuation/MTNGH", json={"beta": 1.0, "tax_rate": 30}).json()
    assert body["inputs"]["beta"]["overridden"] and body["inputs"]["beta"]["value"] == 1.0
    assert body["inputs"]["tax_rate"]["value"] == 30
    assert body["inputs"]["growth"]["overridden"] is False


@pytest.mark.parametrize("payload", [{"tax_rate": 120}, {"beta": "x"}, {"nope": 1}])
def test_valuation_api_rejects_bad_overrides(client, payload):
    assert client.post("/valuation/MTNGH", json=payload).status_code == 422


def test_valuation_api_is_for_equities_only(client):
    assert client.get("/valuation/NOPE").status_code == 404
    assert client.get("/valuation/GHGGOG069931").status_code == 404
    assert client.get("/valuation/AGA").json()["value"] is None


def test_the_stock_page_has_the_valuation_panel(client):
    script = client.get("/static/valuation.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert "window.Valuation = { mount: mount }" in script.text
    page = client.get("/stock/MTNGH").text
    assert '<script src="/static/valuation.js"></script>' in page
    assert page.index("/static/valuation.js") < page.index("<script>")
