"""
Backup FX rates from ExchangeRate-API, for when the Bank of Ghana's site
is down.

BoG's interbank fix is the official rate and stays the primary source
(bog.py). When pulls from BoG keep failing and its latest fix falls
behind (rates.FxRates.backup_active), the service converts at these
instead, and says so wherever they're shown.

We use ExchangeRate-API's open access endpoint: no key, one request per
pull. Base GHS, so each rate is units of the currency per cedi:

    GET https://open.er-api.com/v6/latest/GHS
    {"result": "success", "time_last_update_unix": 1764633601,
     "base_code": "GHS", "rates": {"GHS": 1, "USD": 0.0851, ...}, ...}

What the terms ask (https://www.exchangerate-api.com/terms and
/docs/free, read 2 Dec 2026):

  - Pages that show these rates must link "Rates By Exchange Rate API"
    to https://www.exchangerate-api.com (ATTRIBUTION, ATTRIBUTION_URL).
  - Caching for our own use is fine, commercial use included; the data
    may not be redistributed, so it's held in memory only and never
    written to the FX store.
  - It updates once a day and is rate limited (HTTP 429 for 20 minutes),
    so it's asked at most every BACKUP_REFRESH_SECONDS.
  - They're indicative mid rates with no buy/sell spread, "only suitable
    for informational or illustrative purposes".

Blocking (urllib), so call it from a thread; see rates.py.
"""

import json
import math
import urllib.error
import urllib.request
from datetime import datetime, timezone

from app.fx import BASE, CURRENCIES
from app.models.fx import FxRate

URL = f"https://open.er-api.com/v6/latest/{BASE}"
SOURCE = "exchangerate-api"
SOURCE_NAME = "ExchangeRate-API (backup)"
ATTRIBUTION = "Rates By Exchange Rate API"
ATTRIBUTION_URL = "https://www.exchangerate-api.com"
TIMEOUT_SECONDS = 20
USER_AGENT = "market-integration/1.0 (backup FX rates)"
# It updates once a day; this only notices the new day's rates.
BACKUP_REFRESH_SECONDS = 6 * 3600


class BackupError(Exception):
    """ExchangeRate-API didn't give us rates."""


def parse(body: bytes) -> list[FxRate]:
    """Our currencies' rates from an open access reply with base GHS, as
    cedis per unit (the way FxRate holds every rate). No spread is
    published, so buying and selling are the mid. Dated the day of the
    reply's last update (UTC). Raises BackupError for an error reply or
    anything that isn't one."""
    try:
        data = json.loads(body)
    except ValueError as e:
        raise BackupError(f"not JSON: {e}") from e
    if not isinstance(data, dict) or data.get("result") != "success":
        kind = data.get("error-type", "unknown") if isinstance(data, dict) else "unknown"
        raise BackupError(f"ExchangeRate-API error: {kind}")
    if data.get("base_code") != BASE:
        raise BackupError(f"expected base {BASE}, got {data.get('base_code')!r}")
    rates, updated = data.get("rates"), data.get("time_last_update_unix")
    if not isinstance(rates, dict) or not isinstance(updated, (int, float)):
        raise BackupError("reply has no rates or update time")
    day = datetime.fromtimestamp(updated, timezone.utc).date()
    out = []
    for code in CURRENCIES:
        per_ghs = rates.get(code)
        if not isinstance(per_ghs, (int, float)) or not math.isfinite(per_ghs) or per_ghs <= 0:
            continue
        mid = 1 / per_ghs
        out.append(FxRate(currency=code, date=day, mid=mid, buying=mid, selling=mid,
                          source_pair=BASE + code, source=SOURCE))
    if not out:
        raise BackupError("reply has none of our currencies")
    return out


class ExchangeRateApiClient:
    def __init__(self, url: str = URL, timeout: float = TIMEOUT_SECONDS):
        self._url = url
        self._timeout = timeout

    def fetch(self) -> list[FxRate]:
        req = urllib.request.Request(self._url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as res:
                body = res.read()
        except urllib.error.HTTPError as e:
            raise BackupError(f"{self._url}: HTTP {e.code}" + (" (rate limited)" if e.code == 429 else "")) from e
        except (urllib.error.URLError, OSError) as e:
            raise BackupError(f"{self._url}: {getattr(e, 'reason', e)}") from e
        return parse(body)
