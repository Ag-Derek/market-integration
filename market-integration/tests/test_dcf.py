"""The earnings DCF (app/company/dcf.py and /dcf/{symbol}): two-stage
value per share, the default assumptions and where they come from, and
the cases that get no value."""

from datetime import date, datetime, timezone

import pytest

from app.company.dcf import (
    EQUITY_RISK_PREMIUM, EXPLICIT_YEARS, GROWTH_CAP, GROWTH_FLOOR, RISK_FREE_TENOR_YEARS, TERMINAL_GROWTH,
    dcf, eps_growth, risk_free_rate, sensitivity, value_per_share,
)
from app.models.company import Company, FinancialYear, Sourced
from app.models.fixed_income import CurveInstrument, CurvePoint, GovernmentYieldCurve

AS_OF = date(2026, 3, 31)


def year(fy: int, eps, currency: str = "GHS") -> FinancialYear:
    return FinancialYear(fiscal_year=fy, currency=currency,
                         eps=Sourced(value=eps, source="annual report", as_of=AS_OF) if eps is not None else Sourced())


def company(*years: FinancialYear) -> Company:
    return Company(symbol="TEST", financials=list(years))


def rf(value=15.0) -> dict:
    return {"value": value, "formula": "test", "inputs_as_of": {}, "reason": None if value is not None else "no yield curve",
            "curve_date": "2026-12-01"}


# ---------------------------------------------------------------- the model

def test_value_per_share_by_hand():
    # EPS 1, 10% growth for 2 years, 20% discount, 5% terminal growth.
    out = value_per_share(1.0, 20, 10, 5, 2)
    y1, y2 = 1.1 / 1.2, 1.21 / 1.44
    terminal = 1.21 * 1.05 / (0.20 - 0.05)
    assert [p["eps"] for p in out["projections"]] == pytest.approx([1.1, 1.21])
    assert out["explicit_present_value"] == pytest.approx(y1 + y2)
    assert out["terminal"]["value"] == pytest.approx(terminal)
    assert out["terminal"]["present_value"] == pytest.approx(terminal / 1.44)
    assert out["value"] == pytest.approx(y1 + y2 + terminal / 1.44, rel=1e-6)
    assert out["terminal"]["share_of_value"] == pytest.approx(terminal / 1.44 / out["value"] * 100, abs=0.01)


def test_no_growth_and_no_terminal_growth_is_a_perpetuity():
    # EPS for ever at r: EPS / r, however the years are split.
    for years in (1, 5, 12):
        assert value_per_share(2.0, 25, 0, 0, years)["value"] == pytest.approx(8.0, rel=1e-6)


def test_terminal_growth_must_be_below_the_discount_rate():
    with pytest.raises(ValueError):
        value_per_share(1.0, 10, 5, 10, 5)


def test_sensitivity_is_centred_on_the_base_case_and_blanks_impossible_cells():
    s = sensitivity(1.0, 10, 5, 8, 5)
    assert s["discount_rates"] == [8, 9, 10, 11, 12] and s["terminal_growths"] == [6, 7, 8, 9, 10]
    assert s["values"][2][2] == pytest.approx(value_per_share(1.0, 10, 5, 8, 5)["value"], abs=1e-4)
    assert s["values"][0][2] is None and s["values"][0][4] is None  # 8% growth at an 8% rate
    # Value falls as the discount rate rises.
    assert s["values"][1][0] > s["values"][4][0]


# ---------------------------------------------------------------- growth

def test_growth_is_eps_cagr_from_the_earliest_positive_year_in_the_window():
    out = eps_growth([year(2021, -1.0), year(2022, 1.0), year(2023, 1.1), year(2024, 1.21)])
    assert out["from_year"] == 2022 and out["to_year"] == 2024
    assert out["historical"] == pytest.approx(10.0) and out["value"] == pytest.approx(10.0)
    assert out["capped"] is False


def test_growth_is_held_within_the_floor_and_cap():
    fast = eps_growth([year(2023, 1.0), year(2025, 4.0)])  # 100% a year
    assert fast["historical"] == pytest.approx(100.0) and fast["value"] == GROWTH_CAP and fast["capped"]
    shrinking = eps_growth([year(2023, 4.0), year(2025, 1.0)])
    assert shrinking["historical"] < 0 and shrinking["value"] == GROWTH_FLOOR and shrinking["capped"]


def test_growth_needs_two_positive_years_and_a_positive_latest_one():
    assert eps_growth([])["value"] == GROWTH_FLOOR
    assert eps_growth([year(2025, 1.0)])["historical"] is None
    lost = eps_growth([year(2024, 1.0), year(2025, -0.5)])
    assert lost["historical"] is None and lost["historical_reason"] == "no positive EPS to grow from"


def test_growth_ignores_other_currencies():
    assert eps_growth([year(2023, 1.0, "USD"), year(2025, 4.0, "USD")])["historical"] is None


# ---------------------------------------------------------------- risk-free

def _point(years: float, y: float, segment: str = "ddep") -> CurvePoint:
    return CurvePoint(tenor_years=years, days_to_maturity=round(years * 365.25), yield_=y, segment=segment,
                      maturity_date=date(2030, 1, 1), instruments=[CurveInstrument(symbol="X", description="X", tenor="")])


def _curve(points) -> GovernmentYieldCurve:
    return GovernmentYieldCurve(date=date(2026, 12, 1), as_of=datetime(2026, 12, 1, 17, tzinfo=timezone.utc), points=points)


def test_risk_free_is_the_fitted_curve_at_ten_years():
    flat = _curve([_point(t, 15.0) for t in (0.25, 0.5, 1, 2, 3, 5, 7, 10, 12)])
    out = risk_free_rate(flat)
    assert out["value"] == pytest.approx(15.0, abs=0.01) and out["curve_date"] == "2026-12-01"
    assert str(RISK_FREE_TENOR_YEARS) in out["formula"]


def test_stale_old_gog_closes_dont_move_the_risk_free_rate():
    points = [_point(t, 15.0) for t in (0.25, 0.5, 1, 2, 3, 5, 7, 10, 12)]
    noisy = _curve(points + [_point(9.5, 58.0, "old_gog"), _point(10.5, 40.0, "old_gog")])
    assert risk_free_rate(noisy)["value"] == pytest.approx(15.0, abs=0.01)


def test_no_curve_or_too_few_points_gives_no_risk_free_rate():
    assert risk_free_rate(None)["reason"] == "no yield curve"
    assert risk_free_rate(_curve([_point(1, 15.0), _point(2, 15.0)]))["value"] is None


# ---------------------------------------------------------------- dcf()

GROWER = company(year(2021, 1.0), year(2022, 1.1), year(2023, 1.21), year(2024, 1.331), year(2025, 1.4641))


def test_defaults():
    out = dcf(GROWER, 10.0, AS_OF, "test", rf(15.0))
    a = out["assumptions"]
    assert a["discount_rate"]["value"] == pytest.approx(15.0 + EQUITY_RISK_PREMIUM)
    assert a["growth"]["value"] == pytest.approx(10.0) and a["growth"]["from_year"] == 2021
    assert a["terminal_growth"]["value"] == TERMINAL_GROWTH and a["years"]["value"] == EXPLICIT_YEARS
    assert not any(a[k]["overridden"] for k in ("equity_risk_premium", "discount_rate", "growth", "terminal_growth", "years"))
    assert out["base"] == {"fiscal_year": 2025, "eps": 1.4641, "source": "annual report", "as_of": "2026-03-31"}
    expected = value_per_share(1.4641, 15.0 + EQUITY_RISK_PREMIUM, 10.0, TERMINAL_GROWTH, EXPLICIT_YEARS)["value"]
    assert out["value"] == pytest.approx(expected, abs=1e-4)
    assert out["upside"] == pytest.approx((expected / 10.0 - 1) * 100, abs=0.01)
    assert len(out["projections"]) == EXPLICIT_YEARS and out["reason"] is None


def test_overrides_are_used_and_flagged():
    out = dcf(GROWER, 10.0, AS_OF, "test", rf(15.0), discount_rate=18, growth=5, terminal_growth=6, years=8)
    a = out["assumptions"]
    assert a["discount_rate"]["value"] == 18 and a["discount_rate"]["overridden"]
    assert a["growth"]["value"] == 5 and a["growth"]["default"] == pytest.approx(10.0)
    assert len(out["projections"]) == 8
    assert out["value"] == pytest.approx(value_per_share(1.4641, 18, 5, 6, 8)["value"], abs=1e-4)


def test_the_premium_moves_the_default_discount_rate():
    out = dcf(GROWER, 10.0, AS_OF, "test", rf(15.0), equity_risk_premium=4)
    assert out["assumptions"]["discount_rate"]["value"] == pytest.approx(19.0)


@pytest.mark.parametrize("c, reason", [
    (company(year(2024, 1.0), year(2025, -0.2)), "negative earnings"),
    (company(year(2025, None)), "no eps recorded"),
    (company(year(2025, 1.0, "USD")), "eps only reported in another currency"),
    (None, "no eps recorded"),
])
def test_nothing_to_value(c, reason):
    out = dcf(c, 10.0, AS_OF, "test", rf())
    assert out["value"] is None and out["reason"] == reason
    assert out["projections"] == [] and out["sensitivity"] is None


def test_no_risk_free_rate_asks_for_a_discount_rate():
    out = dcf(GROWER, 10.0, AS_OF, "test", rf(None))
    assert out["value"] is None and "set a discount rate" in out["reason"]
    assert dcf(GROWER, 10.0, AS_OF, "test", rf(None), discount_rate=20)["value"] is not None


def test_no_price_still_values_but_has_no_upside():
    out = dcf(GROWER, None, None, "no price", rf())
    assert out["value"] is not None and out["upside"] is None


@pytest.mark.parametrize("kwargs", [{"terminal_growth": 30}, {"years": 0}, {"years": 16}])
def test_assumptions_that_dont_value_raise(kwargs):
    with pytest.raises(ValueError):
        dcf(GROWER, 10.0, AS_OF, "test", rf(15.0), **kwargs)


def test_a_mostly_terminal_value_is_flagged():
    out = dcf(GROWER, 10.0, AS_OF, "test", rf(5.0), equity_risk_premium=4, terminal_growth=8, years=1)
    assert out["terminal"]["share_of_value"] > 75 and out["terminal_share_warning"]


# ---------------------------------------------------------------- API
# `client` is the session-wide running app from conftest.py.

def test_dcf_api_values_a_listed_equity(client):
    body = client.get("/dcf/mtngh").json()
    assert body["symbol"] == "MTNGH" and body["currency"] == "GHS"
    assert body["assumptions"]["risk_free_rate"]["value"] is not None
    assert body["value"] > 0 and body["price"]["value"] > 0 and body["upside"] is not None
    assert len(body["sensitivity"]["values"]) == 5


def test_dcf_api_takes_overrides(client):
    body = client.get("/dcf/MTNGH", params={"discount_rate": 20, "growth": 0, "terminal_growth": 0, "years": 3}).json()
    assert body["value"] == pytest.approx(body["base"]["eps"] / 0.20, rel=1e-4)
    assert body["assumptions"]["years"]["overridden"]


@pytest.mark.parametrize("params", [{"terminal_growth": 40}, {"years": 0}, {"discount_rate": 0}, {"discount_rate": "x"}])
def test_dcf_api_rejects_assumptions_that_dont_value(client, params):
    assert client.get("/dcf/MTNGH", params=params).status_code == 422


def test_dcf_api_is_for_equities_only(client):
    assert client.get("/dcf/NOPE").status_code == 404
    assert client.get("/dcf/GHGGOG069931").status_code == 404
    # A loss-maker or a USD reporter: a reason, not an error.
    assert client.get("/dcf/ALW").json()["reason"] == "negative earnings"
    assert client.get("/dcf/AGA").json()["reason"] == "eps only reported in another currency"


def test_the_stock_page_has_a_dcf_view(client):
    script = client.get("/static/dcf.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert "window.Dcf = { mount: mount }" in script.text

    page = client.get("/stock/MTNGH").text
    assert '<script src="/static/dcf.js"></script>' in page
    assert page.index("/static/dcf.js") < page.index("<script>")
    assert 'href="#dcf"' in page and 'id="dcf"' in page
