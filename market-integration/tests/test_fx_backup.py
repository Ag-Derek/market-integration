"""Backup FX rates (app/fx/backup.py and FxRates' backup): parsing
ExchangeRate-API's reply (canned, never the network), when the backup
stands in for the Bank of Ghana and when it doesn't, and how /fx/rates,
the forwards and the picker's data label it."""

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from app.fx.backup import ATTRIBUTION, ATTRIBUTION_URL, SOURCE, BackupError, parse
from app.fx.rates import FxRates, previous_business_day
from app.fx.store import FxStore
from app.models.fx import FxRate
from tests.test_fx import FakeSource, fix, weekdays

WEDNESDAY = date(2026, 10, 7)
UPDATED = int(datetime(2026, 10, 7, 0, 2, tzinfo=timezone.utc).timestamp())


def reply(**overrides) -> bytes:
    body = {
        "result": "success", "provider": "https://www.exchangerate-api.com",
        "time_last_update_unix": UPDATED, "base_code": "GHS",
        "rates": {"GHS": 1, "USD": 0.08, "EUR": 0.07, "NGN": 120.0, "XAU": 0.00003},
    }
    body.update(overrides)
    return json.dumps(body).encode()


# ---------------------------------------------------------------- parsing

def test_parse_turns_per_cedi_rates_into_cedis_per_unit():
    rates = {r.currency: r for r in parse(reply())}
    assert set(rates) == {"USD", "EUR", "NGN"}  # only ours; not GHS or gold
    usd = rates["USD"]
    assert usd.mid == pytest.approx(12.5) and usd.per_ghs == pytest.approx(0.08)
    assert usd.buying == usd.selling == usd.mid  # no spread published
    assert usd.date == date(2026, 10, 7) and usd.source == SOURCE and usd.source_pair == "GHSUSD"


@pytest.mark.parametrize("body, message", [
    (b"<html>down</html>", "not JSON"),
    (json.dumps({"result": "error", "error-type": "quota-reached"}).encode(), "quota-reached"),
    (reply(base_code="USD"), "expected base GHS"),
    (reply(rates={"XAU": 1.0}), "none of our currencies"),
    (reply(time_last_update_unix=None), "no rates or update time"),
])
def test_parse_rejects_anything_but_a_good_reply(body, message):
    with pytest.raises(BackupError, match=message):
        parse(body)


def test_parse_skips_a_bad_rate():
    rates = parse(reply(rates={"USD": 0, "EUR": "x", "GBP": 0.06}))
    assert [r.currency for r in rates] == ["GBP"]


# ---------------------------------------------------------------- when it stands in

def test_previous_business_day():
    assert previous_business_day(date(2026, 10, 5)) == date(2026, 10, 2)   # Monday -> Friday
    assert previous_business_day(WEDNESDAY) == date(2026, 10, 6)
    assert previous_business_day(date(2026, 10, 4)) == date(2026, 10, 2)   # Sunday -> Friday


class FakeBackup:
    def __init__(self, day=WEDNESDAY, usd=12.5, fail=False):
        self.day, self.usd, self.fail = day, usd, fail
        self.calls = 0

    def fetch(self):
        self.calls += 1
        if self.fail:
            raise BackupError("also down")
        return [FxRate(currency="USD", date=self.day, mid=self.usd, buying=self.usd, selling=self.usd,
                       source_pair="GHSUSD", source=SOURCE)]


@pytest.fixture
def make(tmp_path):
    """FxRates over BoG history to `last`, with BoG failing from now on
    and `today` as the clock."""
    def build(last, today=WEDNESDAY, backup=None):
        source = FakeSource(list(f for d in weekdays(last - timedelta(days=40), last) for f in [fix(d, mid=11.0)]))
        r = FxRates(FxStore(tmp_path / "fx.db"), source, history_years=1, backup=backup or FakeBackup(),
                    today=lambda: today)
        return r, source
    return build


async def _fail(r, source, today=WEDNESDAY):
    source.fail_after = 0
    return await r.refresh(today=today)


async def test_a_current_bog_fix_never_calls_the_backup(make):
    backup = FakeBackup()
    r, source = make(date(2026, 10, 6), backup=backup)  # Tuesday's fix on Wednesday: current
    await r.refresh(today=WEDNESDAY)
    assert not await _fail(r, source)
    assert backup.calls == 0 and not r.backup_active()
    assert r.latest("USD").source == "bog"


async def test_mondays_friday_fix_is_still_current(make):
    monday = date(2026, 10, 5)
    backup = FakeBackup(day=monday)
    r, source = make(date(2026, 10, 2), today=monday, backup=backup)
    await r.refresh(today=monday)
    assert not await _fail(r, source, monday)
    assert backup.calls == 0


async def test_a_behind_bog_with_failing_pulls_uses_the_backup(make):
    r, source = make(date(2026, 10, 2))  # Friday's fix on Wednesday: behind
    await r.refresh(today=WEDNESDAY)
    assert not await _fail(r, source)
    assert r.backup_active()

    latest = r.latest("USD")
    assert latest.source == SOURCE and latest.mid == 12.5
    assert r.per_ghs("USD") == pytest.approx(0.08)
    assert r.as_of == WEDNESDAY and r.bog_as_of == date(2026, 10, 2)
    # Days BoG has a fix for, or before the backup's date, stay BoG's.
    assert r.on("USD", date(2026, 10, 2)).source == "bog"
    assert r.on("USD", date(2026, 10, 6)).source == "bog"   # Friday's fix still in force
    assert r.on("USD", WEDNESDAY).source == SOURCE
    assert r.on("USD", WEDNESDAY + timedelta(days=1)).source == SOURCE
    assert all(f.source == "bog" for f in r.history("USD"))
    status = r.describe()
    assert status["backup"]["active"] and status["backup"]["as_of"] == "2026-10-07"
    assert status["bog_as_of"] == "2026-10-02" and status["as_of"] == "2026-10-07"


async def test_bog_coming_back_retires_the_backup(make):
    r, source = make(date(2026, 10, 2))
    await r.refresh(today=WEDNESDAY)
    await _fail(r, source)
    assert r.backup_active()
    source.fail_after = None
    source.fixes = [fix(WEDNESDAY, mid=11.5)] + source.fixes
    assert await r.refresh(today=WEDNESDAY)
    assert not r.backup_active() and r.latest("USD").source == "bog" and r.latest("USD").mid == 11.5


async def test_the_backup_is_asked_at_most_every_few_hours(make):
    backup = FakeBackup()
    r, source = make(date(2026, 10, 2), backup=backup)
    await r.refresh(today=WEDNESDAY)
    for _ in range(3):
        await _fail(r, source)
    assert backup.calls == 1


async def test_a_failing_backup_leaves_bogs_rates_in_use(make):
    r, source = make(date(2026, 10, 2), backup=FakeBackup(fail=True))
    await r.refresh(today=WEDNESDAY)
    await _fail(r, source)
    assert not r.backup_active() and r.latest("USD").source == "bog"
    assert "also down" in r.describe()["backup"]["last_error"]


async def test_a_backup_no_newer_than_bog_isnt_used(make):
    r, source = make(date(2026, 10, 2), backup=FakeBackup(day=date(2026, 10, 2)))
    await r.refresh(today=WEDNESDAY)
    await _fail(r, source)
    assert not r.backup_active()


async def test_no_backup_configured(tmp_path):
    source = FakeSource([fix(date(2026, 10, 2))])
    r = FxRates(FxStore(tmp_path / "fx.db"), source, history_years=1, today=lambda: WEDNESDAY)
    await r.refresh(today=WEDNESDAY)
    assert not await _fail(r, source)
    assert not r.backup_active() and r.describe()["backup"]["active"] is False


# ---------------------------------------------------------------- API
# The session-wide app never pulls (FX_REFRESH_SECONDS=0); these put a
# backup rate in place by hand, as a failed pull would.

@pytest.fixture
def bog_in_memory(client, monkeypatch):
    """BoG fixes to today, in memory only, so the shared database (and
    the other modules' rates in it) is left alone; monkeypatch puts the
    index back afterwards."""
    from app.main import fx_rates

    today = datetime.now(timezone.utc).date()
    bog = [FxRate(currency="USD", date=d, mid=11.0, buying=10.99, selling=11.01, source_pair="USDGHS")
           for d in weekdays(today - timedelta(days=30), today)]
    monkeypatch.setattr(fx_rates, "_index", {"USD": ([r.date for r in bog], bog)})
    monkeypatch.setattr(fx_rates, "_backup", {})
    return fx_rates


@pytest.fixture
def backup_in_use(bog_in_memory, monkeypatch):
    fx_rates = bog_in_memory
    bog_last = fx_rates.bog_as_of
    later = bog_last + timedelta(days=7)
    rate = FxRate(currency="USD", date=later, mid=12.5, buying=12.5, selling=12.5, source_pair="GHSUSD", source=SOURCE)
    monkeypatch.setattr(fx_rates, "_backup", {"USD": rate})
    monkeypatch.setattr(fx_rates, "last_error", "BogError: The read operation timed out")
    monkeypatch.setattr(fx_rates, "_today", lambda: later)
    return fx_rates, bog_last, later


def test_rates_label_backup_rows_and_carry_the_attribution(client, backup_in_use):
    _, bog_last, later = backup_in_use
    body = client.get("/fx/rates").json()
    usd = next(r for r in body["currencies"] if r["code"] == "USD")
    assert usd["source"] == SOURCE and usd["ghs_per_unit"] == 12.5 and usd["date"] == later.isoformat()
    assert usd["buying"] is None and usd["selling"] is None
    assert usd["previous_mid"] == pytest.approx(11.0)  # the move since BoG's last fix
    assert body["backup"]["attribution"] == ATTRIBUTION and body["backup"]["attribution_url"] == ATTRIBUTION_URL
    assert body["backup"]["bog_as_of"] == bog_last.isoformat()
    assert body["status"]["backup"]["active"]


def test_rates_for_a_day_bog_covers_are_bogs(client, backup_in_use):
    _, bog_last, _ = backup_in_use
    body = client.get(f"/fx/rates?date={bog_last}").json()
    assert all(r["source"] == "bog" for r in body["currencies"]) and body["backup"] is None


def test_rates_without_a_backup_have_no_backup_note(client, bog_in_memory):
    body = client.get("/fx/rates").json()
    assert body["backup"] is None and all(r["source"] == "bog" for r in body["currencies"])


def test_the_pages_show_the_backup_and_its_credit(client):
    fx_page = client.get("/fx").text
    assert 'id="backup"' in fx_page and "renderBackup(body.backup)" in fx_page
    picker = client.get("/static/currency.js").text
    assert "rates.backup.attribution" in picker and "cur-attr" in picker
