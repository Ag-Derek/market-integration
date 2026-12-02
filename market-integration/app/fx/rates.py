"""
The FX rates the service converts at: Bank of Ghana fixes from the
store, indexed for lookup by currency and day, and kept current by
refresh().

refresh() pulls from BoG (bog.py) into the store, then re-reads it. The
first time, and whenever the stored history doesn't reach back
HISTORY_YEARS, it fetches all of it (about 30 requests, a minute or
so); after that only what's new since the latest stored day. It never
raises: a failure is logged and kept for /health, the rates already
stored stay in use, and the caller tries again later (main.fx_loop).

**Backup.** Given a backup source (backup.py, ExchangeRate-API), a
failed pull also checks whether BoG's latest fix has fallen behind:
older than the business day before today (BoG publishes on business
days, so on a Monday Friday's fix is current). If so, it fetches backup
rates, at most every BACKUP_REFRESH_SECONDS, and while BoG keeps failing
they stand in for any day after BoG's latest fix: latest(), on() and
per_ghs() return them. History, and every day BoG has a fix for, stay
BoG's. The first successful pull from BoG retires them. They're held in
memory only: the backup's terms don't allow redistributing its data.
"""

import asyncio
import logging
import threading
from bisect import bisect_left, bisect_right
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional, Protocol

from app.fx import BASE, CURRENCIES, Fix, normalize
from app.fx.backup import BACKUP_REFRESH_SECONDS
from app.fx.store import FxStore
from app.models.fx import FxRate

logger = logging.getLogger(__name__)

# How far back to hold fixes: the mock's daily history is 10 years
# (market_connector.DAILY_HISTORY_YEARS), and a weekly candle's fix is
# the one for its last day, so a year more covers every chart.
HISTORY_YEARS = 11
# History reaching to within this of the start counts as complete (the
# start may fall on a weekend or holiday, when BoG publishes nothing).
BACKFILL_SLACK = timedelta(days=7)
# After a failed refresh, how soon to try again.
RETRY_SECONDS = 300


class FxSource(Protocol):
    def fetch_since(self, since: date, on_page: Callable[[list[Fix]], None]) -> int: ...


class BackupSource(Protocol):
    def fetch(self) -> list[FxRate]: ...


def previous_business_day(day: date) -> date:
    """The weekday before `day` (BoG's holidays aren't known here)."""
    day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


class _Stopped(Exception):
    pass


class FxRates:
    def __init__(self, store: FxStore, source: FxSource, history_years: int = HISTORY_YEARS,
                 backup: Optional[BackupSource] = None, today: Optional[Callable[[], date]] = None):
        self._store = store
        self._source = source
        self._history_years = history_years
        self._backup_source = backup
        self._backup: dict[str, FxRate] = {}
        self.backup_fetched_at: Optional[datetime] = None
        self.backup_error: Optional[str] = None
        self._today = today or (lambda: datetime.now(timezone.utc).date())
        # currency -> (dates, rates), both oldest first.
        self._index: dict[str, tuple[list[date], list[FxRate]]] = {}
        self._closing = threading.Event()
        self.last_attempt_at: Optional[datetime] = None
        self.last_success_at: Optional[datetime] = None
        self.last_error: Optional[str] = None

    # ------------------------------------------------------------ loading

    def reload(self) -> None:
        """Re-read the store. Blocking: SQLite."""
        by_code: dict[str, list[FxRate]] = {}
        for fix in self._store.all():
            rate = normalize(fix)
            if rate is not None:
                by_code.setdefault(rate.currency, []).append(rate)
        self._index = {code: ([r.date for r in rates], rates) for code, rates in by_code.items()}

    def history_start(self, today: date) -> date:
        return today - timedelta(days=round(365.25 * self._history_years))

    async def refresh(self, today: Optional[date] = None) -> bool:
        """Pull what's missing from BoG into the store and re-read it.
        True if the pull succeeded. Each page is stored as it arrives, so
        a pull that fails part-way still keeps what it got."""
        now = datetime.now(timezone.utc)
        today = today or now.date()
        self.last_attempt_at = now
        start = self.history_start(today)
        span = await asyncio.to_thread(self._store.span)
        since = start if span is None or span[0] > start + BACKFILL_SLACK else span[1]

        def on_page(fixes: list[Fix]) -> None:
            if self._closing.is_set():
                raise _Stopped()
            self._store.upsert(fixes)
            # Pages come newest first: with nothing held yet (a first
            # start), the first one makes the latest fixes usable at once
            # rather than after the whole backfill.
            if not self._index:
                self.reload()

        try:
            n = await asyncio.to_thread(self._source.fetch_since, since, on_page)
        except _Stopped:
            return False
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            logger.warning("Bank of Ghana FX refresh failed (still using stored rates): %s", self.last_error)
            await asyncio.to_thread(self.reload)
            await self._refresh_backup(today, now)
            return False
        await asyncio.to_thread(self.reload)
        self.last_success_at = datetime.now(timezone.utc)
        self.last_error = None
        if self._backup:
            logger.info("Bank of Ghana FX rates are back; backup rates retired")
        self._backup = {}
        logger.info("Bank of Ghana FX rates refreshed from %s: %d rows, latest fix %s", since, n, self.as_of)
        return True

    def bog_behind(self, today: Optional[date] = None) -> bool:
        """BoG's latest fix is older than the business day before today
        (or there's none)."""
        today = today or self._today()
        return self.bog_as_of is None or self.bog_as_of < previous_business_day(today)

    async def _refresh_backup(self, today: date, now: datetime) -> None:
        """After a failed pull: fetch backup rates if BoG has fallen
        behind and ours are missing or due. Never raises."""
        if self._backup_source is None or not self.bog_behind(today):
            return
        if self._backup and self.backup_fetched_at and \
                (now - self.backup_fetched_at).total_seconds() < BACKUP_REFRESH_SECONDS:
            return
        try:
            rates = await asyncio.to_thread(self._backup_source.fetch)
        except Exception as e:
            self.backup_error = f"{type(e).__name__}: {e}"
            logger.warning("Backup FX rates failed too: %s", self.backup_error)
            return
        self._backup = {r.currency: r for r in rates}
        self.backup_fetched_at = now
        self.backup_error = None
        logger.warning("Bank of Ghana FX rates are behind (latest fix %s); converting at backup rates of %s",
                       self.bog_as_of, self.backup_as_of)

    def backup_active(self, today: Optional[date] = None) -> bool:
        """Backup rates stand in: BoG pulls are failing, its latest fix
        is behind, and the backup is newer than it."""
        if not self._backup or self.last_error is None or not self.bog_behind(today):
            return False
        return self.bog_as_of is None or self.backup_as_of > self.bog_as_of

    def _backup_for(self, code: str, day: Optional[date] = None) -> Optional[FxRate]:
        """The backup rate standing in for `code` on `day` (now if None):
        only from the backup's own date, and only after BoG's latest fix
        for it."""
        if not self.backup_active():
            return None
        rate = self._backup.get(code)
        if rate is None:
            return None
        entry = self._index.get(code)
        bog_last = entry[0][-1] if entry else None
        if day is not None and (day < rate.date or (bog_last is not None and day <= bog_last)):
            return None
        return rate

    def close(self) -> None:
        """Stop a pull in progress at its next page."""
        self._closing.set()

    # ------------------------------------------------------------ lookups

    def currencies(self) -> list[str]:
        """The currencies we have rates for, in CURRENCIES order."""
        backup = self._backup if self.backup_active() else {}
        return [code for code in CURRENCIES if code in self._index or code in backup]

    def has(self, code: str) -> bool:
        return code == BASE or code in self._index or (code in self._backup and self.backup_active())

    def latest(self, code: str) -> Optional[FxRate]:
        """The newest rate for `code`: BoG's latest fix, or the backup's
        while it stands in (backup_active)."""
        backup = self._backup_for(code)
        if backup is not None:
            return backup
        entry = self._index.get(code)
        return entry[1][-1] if entry else None

    def on(self, code: str, day: date) -> Optional[FxRate]:
        """The fix in force on `day`: the latest published on or before
        it (BoG publishes on business days only). Before the history
        starts, the earliest there is. A day after BoG's latest fix gets
        the backup rate while it stands in."""
        backup = self._backup_for(code, day)
        if backup is not None:
            return backup
        entry = self._index.get(code)
        if not entry:
            return None
        dates, rates = entry
        return rates[max(bisect_right(dates, day) - 1, 0)]

    def history(self, code: str, since: Optional[date] = None) -> list[FxRate]:
        """Every fix held for `code` published on or after `since` (all
        if None), oldest first; empty if we have no rate for it."""
        entry = self._index.get(code)
        if not entry:
            return []
        dates, rates = entry
        return rates[bisect_left(dates, since):] if since else list(rates)

    def per_ghs(self, code: str, day: Optional[date] = None) -> Optional[float]:
        """Units of `code` one cedi buys at the mid: on `day`, or at the
        latest fix. 1 for cedis; None if we have no rate for it."""
        if code == BASE:
            return 1.0
        rate = self.latest(code) if day is None else self.on(code, day)
        return None if rate is None else rate.per_ghs

    @property
    def bog_as_of(self) -> Optional[date]:
        """The newest BoG fix held, for any currency."""
        dates = [entry[0][-1] for entry in self._index.values()]
        return max(dates) if dates else None

    @property
    def backup_as_of(self) -> Optional[date]:
        return max(r.date for r in self._backup.values()) if self._backup else None

    @property
    def as_of(self) -> Optional[date]:
        """The date of the newest rate in use: the backup's while it
        stands in, else BoG's latest fix."""
        return self.backup_as_of if self.backup_active() else self.bog_as_of

    def describe(self) -> dict:
        """Where the rates stand, for /health and /fx/rates."""
        return {
            "as_of": self.as_of.isoformat() if self.as_of else None,
            "bog_as_of": self.bog_as_of.isoformat() if self.bog_as_of else None,
            "currencies": len(self.currencies()),
            "last_attempt_at": self.last_attempt_at.isoformat() if self.last_attempt_at else None,
            "last_success_at": self.last_success_at.isoformat() if self.last_success_at else None,
            "last_error": self.last_error,
            "backup": {
                "active": self.backup_active(),
                "as_of": self.backup_as_of.isoformat() if self.backup_as_of else None,
                "fetched_at": self.backup_fetched_at.isoformat() if self.backup_fetched_at else None,
                "last_error": self.backup_error,
            },
        }
