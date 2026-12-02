"""
Central config. Values come from environment variables (see .env.example)
so nothing provider-specific is hardcoded once a real connector exists.
"""

import os
from pathlib import Path
from typing import Optional, get_args

from dotenv import load_dotenv

from app.instruments import INSTRUMENTS, streamable, streamable_symbols
from app.models.instrument import FixedIncomeSegment
from app.econ import CALENDAR_PATH as ECON_SEED_PATH
from app.session import CALENDAR_PATH

load_dotenv()


def _symbols_from_env() -> list[str]:
    raw = os.getenv("MARKET_SYMBOLS", "").strip()
    if not raw:
        return streamable_symbols()
    symbols = [s.strip().upper() for s in raw.split(",") if s.strip()]
    unknown = [s for s in symbols if s not in INSTRUMENTS]
    if unknown:
        raise ValueError(
            f"MARKET_SYMBOLS contains symbols missing from the instrument master "
            f"(data/instruments.json): {', '.join(unknown)}"
        )
    not_streamable = [s for s in symbols if not streamable(INSTRUMENTS[s])]
    if not_streamable:
        raise ValueError(
            f"MARKET_SYMBOLS contains symbols the equity feed can't carry (only active "
            f"equities are streamed): {', '.join(not_streamable)}"
        )
    return symbols


# Symbols the feed tracks, comma separated, e.g. "MTNGH,GCB,SCB". Unset or
# empty tracks every active equity in the instrument master
# (data/instruments.json).
SYMBOLS: list[str] = _symbols_from_env()

# SQLite database holding the instruments table and aggregated candles.
# Relative paths resolve against the directory the service is started in.
DB_PATH: Path = Path(os.getenv("MARKET_DB_PATH", "market_data.db"))

# How often the mock connector emits an update, in seconds
MOCK_INTERVAL_SECONDS: float = float(os.getenv("MOCK_INTERVAL_SECONDS", "0.5"))

# "mock" (default): the calibrated GSE equities mock. "load": synthetic
# equities at a fixed tick rate instead, for load tests and the
# benchmark (app/connectors/load_connector.py, bench/benchmark.py).
FEED_MODE: str = os.getenv("FEED_MODE", "mock").strip().lower()
if FEED_MODE not in ("mock", "load"):
    raise ValueError(f"FEED_MODE must be 'mock' or 'load', got {FEED_MODE!r}")

# Load mode only. LOAD_TICKS_PER_SECOND is the overall rate; leave it
# empty to use LOAD_TICKS_PER_INSTRUMENT x LOAD_INSTRUMENTS instead.
# Bursts multiply the rate by LOAD_BURST_MULTIPLIER for
# LOAD_BURST_SECONDS, starting LOAD_BURST_AFTER_SECONDS into the stream
# and, if LOAD_BURST_EVERY_SECONDS is set, repeating that often
# (LOAD_BURST_SECONDS=0: no bursts).
LOAD_INSTRUMENTS: int = int(os.getenv("LOAD_INSTRUMENTS", "100"))
LOAD_TICKS_PER_SECOND: Optional[float] = (
    float(os.environ["LOAD_TICKS_PER_SECOND"]) if os.getenv("LOAD_TICKS_PER_SECOND", "").strip() else None
)
LOAD_TICKS_PER_INSTRUMENT: float = float(os.getenv("LOAD_TICKS_PER_INSTRUMENT", "1"))
LOAD_BURST_MULTIPLIER: float = float(os.getenv("LOAD_BURST_MULTIPLIER", "10"))
LOAD_BURST_SECONDS: float = float(os.getenv("LOAD_BURST_SECONDS", "0"))
LOAD_BURST_AFTER_SECONDS: float = float(os.getenv("LOAD_BURST_AFTER_SECONDS", "30"))
LOAD_BURST_EVERY_SECONDS: float = float(os.getenv("LOAD_BURST_EVERY_SECONDS", "0"))

# Per-subscriber queue size on the MarketDataBuffer for plain
# subscribe() consumers, which drop the oldest tick when they fall
# behind (app/queue/market_buffer.py). The live display branch
# (processor/gateway) is conflated instead, latest tick per symbol, so it
# has no queue.
QUEUE_MAX_SIZE: int = int(os.getenv("QUEUE_MAX_SIZE", "200"))

# How often, at most, each WebSocket client is sent its subscribed
# symbols' latest ticks, in milliseconds: one batched message per
# interval, whatever the tick rate (#20). 0 sends as soon as there is
# something new (still batched).
WS_SEND_INTERVAL_MS: float = float(os.getenv("WS_SEND_INTERVAL_MS", "250"))

# Watchlists (#26): the most equities a user may pin, and the list a new
# user starts with (comma separated, in order). Checked against the
# instrument master at startup (app/watchlists/).
WATCHLIST_MAX_PINS: int = int(os.getenv("WATCHLIST_MAX_PINS", "12"))
WATCHLIST_DEFAULT: list[str] = [
    s.strip().upper() for s in os.getenv("WATCHLIST_DEFAULT", "MTNGH,GCB,SCB,EGH,GOIL,CAL").split(",") if s.strip()
]

# Currency conversion (app/fx/): how often to check the Bank of Ghana
# for a new interbank fix, in seconds. BoG publishes once a business
# day, so hourly picks it up within the hour. The first pull also
# fetches the history (about a minute), in the background. 0 never
# pulls: conversion uses whatever is already stored (tests, offline).
FX_REFRESH_SECONDS: float = float(os.getenv("FX_REFRESH_SECONDS", "3600"))

# Backup FX rates (app/fx/backup.py): when BoG pulls keep failing and its
# latest fix is two business days or more old, convert at ExchangeRate-
# API's daily rates instead, labelled as such. "0" turns the backup off,
# so an outage only makes BoG's rates older.
FX_BACKUP_ENABLED: bool = os.getenv("FX_BACKUP_ENABLED", "1") != "0"

# Synthetic forwards (app/fx/overnight.py): how often to pull SOFR, €STR
# and SONIA, in seconds. Each is published once a business day, and a
# pull is a few KB from each publisher. 0 never pulls.
OVERNIGHT_REFRESH_SECONDS: float = float(os.getenv("OVERNIGHT_REFRESH_SECONDS", "3600"))

# Auction tracker (app/auctions/): how often to check the Bank of
# Ghana's T-bill auction rates, in seconds. Results come out once a
# week, after the Friday auction; hourly picks them up within the hour.
# The first pull fetches the whole table (a few seconds). 0 never pulls.
AUCTION_REFRESH_SECONDS: float = float(os.getenv("AUCTION_REFRESH_SECONDS", "3600"))

# Economic calendar (app/econ/): how often to pull BoG's policy rate
# history and GSS's release calendar, in seconds (both change rarely:
# six MPC decisions a year, a quarterly calendar update, a status flip
# when a release is out). 0 never pulls. The MPC meeting dates are a
# seed file kept by hand, like the holidays.
ECON_REFRESH_SECONDS: float = float(os.getenv("ECON_REFRESH_SECONDS", "21600"))

# Commodity prices (app/commodities/): how often to pull the World Bank's
# monthly Pink Sheet, in seconds. It is updated once a month, in the
# first week, and a pull is the whole workbook (about 600 KB), so daily
# picks a release up within the day. 0 never pulls: what's stored is
# shown (tests, offline).
COMMODITY_REFRESH_SECONDS: float = float(os.getenv("COMMODITY_REFRESH_SECONDS", "86400"))
ECON_CALENDAR_PATH: Path = Path(os.getenv("ECON_CALENDAR_PATH", str(ECON_SEED_PATH)))

# Queue size for the branches that must see every tick (the candle
# aggregator; alerts). When one is full anyway, the buffer pauses the
# feed up to LOSSLESS_BLOCK_SECONDS for it to make room before dropping
# the oldest tick (logged, counted in /metrics, candles flagged).
LOSSLESS_QUEUE_MAX_SIZE: int = int(os.getenv("LOSSLESS_QUEUE_MAX_SIZE", "10000"))
LOSSLESS_BLOCK_SECONDS: float = float(os.getenv("LOSSLESS_BLOCK_SECONDS", "0.5"))

# Trading calendar: session hours, trading days and public holidays.
MARKET_CALENDAR_PATH: Path = Path(os.getenv("MARKET_CALENDAR_PATH", str(CALENDAR_PATH)))

# Pins the reported session state to open, pre_open or closed regardless
# of the clock. For development outside GSE hours: the mock only trades
# while the market is open. Leave empty in production.
MARKET_SESSION_OVERRIDE: str = os.getenv("MARKET_SESSION_OVERRIDE", "").strip()

# How long the feed may go without a heartbeat (anything at all from the
# provider, trade or not) before the badge says "Delayed".
FEED_STALE_SECONDS: float = float(os.getenv("FEED_STALE_SECONDS", "15"))

# How often WebSocket clients get a "status" message (session + feed).
# Clients treat a few missed ones as a lost connection.
STATUS_INTERVAL_SECONDS: float = float(os.getenv("STATUS_INTERVAL_SECONDS", "5"))

# Reconnecting a dropped feed (app/connectors/supervisor.py): the first
# retry waits about RECONNECT_INITIAL_DELAY_SECONDS, each later one twice
# as long, never more than RECONNECT_MAX_DELAY_SECONDS. RECONNECT_JITTER
# (0-1) is the fraction of each delay that is randomised, so many
# clients dropped at once don't all retry in step.
RECONNECT_INITIAL_DELAY_SECONDS: float = float(os.getenv("RECONNECT_INITIAL_DELAY_SECONDS", "1"))
RECONNECT_MAX_DELAY_SECONDS: float = float(os.getenv("RECONNECT_MAX_DELAY_SECONDS", "30"))
RECONNECT_JITTER: float = float(os.getenv("RECONNECT_JITTER", "0.5"))

# Plausible range for a fixed-income yield, in % a year; a bill or bond
# tick with any yield outside it is rejected. Wide on purpose: the
# 28-Sep-2026 GFIM sample has a real 58.59% close on an Old GoG bond.
FI_YIELD_MIN: float = float(os.getenv("FI_YIELD_MIN", "0"))
FI_YIELD_MAX: float = float(os.getenv("FI_YIELD_MAX", "100"))

# The fixed-income mock (GFIM). How often its stream wakes to send
# trades and due quotes, in seconds.
FI_MOCK_INTERVAL_SECONDS: float = float(os.getenv("FI_MOCK_INTERVAL_SECONDS", "0.5"))


def _quote_intervals_from_env() -> dict[str, float]:
    raw = os.getenv("FI_QUOTE_INTERVALS", "").strip()
    out: dict[str, float] = {}
    for item in filter(None, (part.strip() for part in raw.split(","))):
        key, _, value = (x.strip() for x in item.partition("="))
        try:
            seconds = float(value)
        except ValueError:
            raise ValueError(
                f"FI_QUOTE_INTERVALS: expected segment=seconds or SYMBOL=seconds, got {item!r}"
            ) from None
        segment = key.lower()
        out[segment if segment in get_args(FixedIncomeSegment) else key.upper()] = seconds
    return out


# Seconds between two-way quotes per security, overriding the defaults
# in app/connectors/fixed_income_connector.py, e.g.
# "treasury_bill=2,ddep=5,GHGGOG069931=0.5": a segment (new_gog, ddep,
# old_gog, treasury_bill, corporate) or a symbol (ISIN); 0 = only when it
# trades.
FI_QUOTE_INTERVALS: dict[str, float] = _quote_intervals_from_env()

# > 0 runs the fixed-income mock in burst mode for the whole process:
# every security quoted this many times a second, in session or not. For
# load and throughput tests only.
FI_BURST_RATE: float = float(os.getenv("FI_BURST_RATE", "0"))

# GFIM session hours (GFIM Rules 2022, Rule 12), GMT. Trading days and
# holidays are the equity calendar's.
FI_SESSION_OPEN: str = os.getenv("FI_SESSION_OPEN", "09:00")
FI_SESSION_CLOSE: str = os.getenv("FI_SESSION_CLOSE", "16:00")

# The Ghana Commodity Exchange (GCX) mock: how often its stream wakes, in
# seconds, and its session hours, GMT. 09:00-15:00 is what gcx.com.gh
# gives on its contract pages (its home page says 8 AM - 4 PM; see
# docs/commodities-gcx.md). Trading days and holidays are the equity
# calendar's.
GCX_MOCK_INTERVAL_SECONDS: float = float(os.getenv("GCX_MOCK_INTERVAL_SECONDS", "0.5"))
GCX_SESSION_OPEN: str = os.getenv("GCX_SESSION_OPEN", "09:00")
GCX_SESSION_CLOSE: str = os.getenv("GCX_SESSION_CLOSE", "15:00")

# Trade tickets (app/tickets/): business days from trade to settlement
# for equities. Bills and bonds use GFIM's T+2 (Rule 28). Not yet
# confirmed against the GSE/CSD rule book: check before relying on it.
EQUITY_SETTLEMENT_LAG: int = int(os.getenv("EQUITY_SETTLEMENT_LAG", "3"))
# GCX spot contracts settle T+1 (gcx.com.gh: "sellers are paid and
# buyers receive full delivery within 24 hours after trade").
COMMODITY_SETTLEMENT_LAG: int = int(os.getenv("COMMODITY_SETTLEMENT_LAG", "1"))

# How tickets reach the depository (app/connectors/depository.py):
# "email" sends each as a PDF to DEPOSITORY_EMAIL (copied to
# DEPOSITORY_EMAIL_CC, comma separated), from MAIL_FROM, through
# SMTP_HOST; with no SMTP_HOST the emails are saved as .eml files in
# DEPOSITORY_OUTBOX to send by hand. "mock" files them at once with a
# made-up reference, for development and tests.
DEPOSITORY_MODE: str = os.getenv("DEPOSITORY_MODE", "mock").strip().lower()
if DEPOSITORY_MODE not in ("mock", "email"):
    raise ValueError(f"DEPOSITORY_MODE must be 'mock' or 'email', got {DEPOSITORY_MODE!r}")
DEPOSITORY_EMAIL: str = os.getenv("DEPOSITORY_EMAIL", "").strip()
DEPOSITORY_EMAIL_CC: tuple[str, ...] = tuple(
    a.strip() for a in os.getenv("DEPOSITORY_EMAIL_CC", "").split(",") if a.strip()
)
if DEPOSITORY_MODE == "email" and not DEPOSITORY_EMAIL:
    raise ValueError("DEPOSITORY_MODE=email needs DEPOSITORY_EMAIL, the depository's address")
MAIL_FROM: str = os.getenv("MAIL_FROM", "").strip()
SMTP_HOST: str = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
SMTP_USERNAME: str = os.getenv("SMTP_USERNAME", "")
SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "")
DEPOSITORY_OUTBOX: Path = Path(os.getenv("DEPOSITORY_OUTBOX", "outbox"))
if DEPOSITORY_MODE == "email" and SMTP_HOST and not MAIL_FROM:
    raise ValueError("Sending through SMTP_HOST needs MAIL_FROM, the address tickets are sent from")

# Placeholders for when a real provider is chosen — unused by the mock.
MARKET_PROVIDER_URL: str = os.getenv("MARKET_PROVIDER_URL", "")
MARKET_PROVIDER_API_KEY: str = os.getenv("MARKET_PROVIDER_API_KEY", "")
