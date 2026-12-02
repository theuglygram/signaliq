"""Twelve Data market data (free "Basic" plan, API key required).

Serves XAUUSD, GBPUSD and EURUSD. XAGUSD is NOT available on the free plan (Twelve
Data answers HTTP 404 "available starting with the Grow or Venture plan"; checked
2026-12-01), so it is reported as unavailable and never given substitute data.

CAVEAT: Twelve Data spot prices can differ from a broker's CFD price (spread, markup,
the broker's own price feed). The caveat is returned in every response and shown in
the UI.

How the raw feed is turned into SignalIQ candles (observed on the live API):
- Twelve Data returns candles 24/7, including weekends when forex and metals are
  closed (gold sits almost flat; FX drifts a little). Candles that lie entirely inside
  the weekly closure (see app/market/sessions.py) are dropped, so a weekend is a gap,
  as on a broker's chart. Dropped ranges are still recorded as covered in the cache.
- The response includes the in-progress candle. A candle is kept only once
  open + duration <= Twelve Data's server time (the HTTP `Date` header).
- Twelve Data's own 4h and daily bars shift with daylight saving (4h bars start at
  00/04/.. UTC in winter but 01/05/.. UTC in summer; daily bars run 20:00->20:00 UTC in
  winter, 21:00 in summer), which fits neither our UTC grid nor the forex New York close.
  So H4 and D1 are built here from closed H1 candles:
    H4 = fixed UTC 4-hour buckets (00, 04, ... 20 UTC), the same grid as Binance;
    D1 = New York trading day (17:00 -> 17:00 New York), labelled 00:00 UTC of the
         trading date (5 bars a week).
  A bucket is only returned once it has fully closed by Twelve Data's clock.
- Volume is not provided for forex/metals and stays NaN.

THE API KEY: sent only in the `Authorization: apikey ...` header (never in the URL),
never logged, and scrubbed from any text that could reach a response.
"""

import email.utils
import logging
import math
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
import pandas as pd

from app.instruments import INSTRUMENTS
from app.market.candles import empty_frame, frame_from_rows, validate_candles
from app.market.errors import (
    ProviderAuthError,
    ProviderBadDataError,
    ProviderDailyLimitError,
    ProviderError,
    ProviderNotConfiguredError,
    ProviderRateLimitedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    UnknownSymbolError,
)
from app.market.providers.base import (
    CandleFetch,
    MarketDataProvider,
    PriceQuote,
    SourceInfo,
)
from app.market.ratelimit import BudgetUsage, RequestBudget
from app.market.sessions import (
    CALENDARS,
    DAY_MS,
    NEW_YORK,
    SessionCalendar,
    WeeklySession,
    utc_midnight_ms,
)
from app.market.timeframes import Timeframe, align_down, align_up, last_closed_open_time

logger = logging.getLogger("signaliq.market.twelvedata")

_SYMBOLS = {"XAUUSD": "XAU/USD", "GBPUSD": "GBP/USD", "EURUSD": "EUR/USD"}
_UNAVAILABLE = {
    "XAGUSD": (
        "Silver (XAG/USD) is not included in the Twelve Data free plan: Twelve Data says "
        "it needs the Grow plan or higher. No substitute data is used."
    ),
}
_INTERVALS = {
    Timeframe.M5: "5min",
    Timeframe.M15: "15min",
    Timeframe.H1: "1h",
}  # H4 and D1 are built from H1 (see the module doc)
PAGE_SIZE = 5000  # Twelve Data's maximum outputsize per request.
H1_MS = Timeframe.H1.ms

CAVEAT = (
    "Twelve Data (spot), may differ from the broker's price: spread, broker markup and "
    "the broker's own price feed. Weekend candles are dropped while the market is closed."
)
MISSING_KEY = (
    "Twelve Data API key is missing. Add SIGNALIQ_TWELVEDATA_API_KEY=<your key> to "
    "apps/api/.env and restart the API. Get a free key at https://twelvedata.com."
)


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _fmt(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%d %H:%M:%S")


def _parse_dt(text: str) -> int:
    """Twelve Data datetime in UTC ("2026-12-01 20:00:00" or "2026-12-01") -> epoch ms."""
    fmt = "%Y-%m-%d %H:%M:%S" if " " in text else "%Y-%m-%d"
    return int(datetime.strptime(text, fmt).replace(tzinfo=UTC).timestamp() * 1000)


def calendar_for(symbol: str) -> SessionCalendar:
    inst = next((i for i in INSTRUMENTS if i.symbol == symbol), None)
    if inst is None:
        raise UnknownSymbolError(f"Unknown symbol {symbol}.")
    return CALENDARS[inst.session]


class TwelveDataProvider(MarketDataProvider):
    name = "twelvedata"

    def __init__(
        self,
        api_key: str | None,
        budget: RequestBudget,
        base_url: str = "https://api.twelvedata.com",
        *,
        client: httpx.Client | None = None,
        timeout_s: float = 15.0,
        max_retries: int = 2,
        price_ttl_s: float = 60.0,
        sleep: Callable[[float], None] = time.sleep,
        clock_ms: Callable[[], int] = _now_ms,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.__key = (api_key or "").strip() or None
        self.budget = budget
        self.price_ttl_s = price_ttl_s
        headers = {"User-Agent": "SignalIQ/0.1 (personal analysis tool)"}
        if self.__key:
            headers["Authorization"] = f"apikey {self.__key}"
        self._client = client or httpx.Client(
            base_url=self.base_url, timeout=httpx.Timeout(timeout_s, connect=5.0)
        )
        self._headers = headers
        self._max_retries = max_retries
        self._sleep = sleep
        self._clock_ms = clock_ms

    def __repr__(self) -> str:  # never show the key
        return f"TwelveDataProvider(base_url={self.base_url!r}, configured={self.configured})"

    # -- metadata --------------------------------------------------------------

    @property
    def configured(self) -> bool:
        return self.__key is not None

    def not_configured_message(self) -> str | None:
        return None if self.configured else MISSING_KEY

    def supported_symbols(self) -> tuple[str, ...]:
        return tuple(_SYMBOLS)

    def unavailable_reason(self, symbol: str) -> str | None:
        return _UNAVAILABLE.get(symbol)

    def provider_symbol(self, symbol: str) -> str:
        try:
            return _SYMBOLS[symbol]
        except KeyError:
            raise UnknownSymbolError(f"Twelve Data provider does not serve {symbol}.") from None

    def source(self, symbol: str) -> SourceInfo:
        return SourceInfo(
            provider="twelvedata",
            market="spot",
            quote_currency="USD",
            label="Twelve Data (spot)",
            caveat=CAVEAT,
        )

    def usage(self) -> BudgetUsage:
        return self.budget.usage()

    # -- HTTP --------------------------------------------------------------------

    def _scrub(self, text: str) -> str:
        return text.replace(self.__key, "<redacted>") if self.__key else text

    def _server_ms(self, response: httpx.Response) -> int:
        """Twelve Data's clock from the HTTP Date header (1 s resolution)."""
        raw = response.headers.get("date")
        if raw:
            try:
                return int(email.utils.parsedate_to_datetime(raw).timestamp() * 1000)
            except (TypeError, ValueError):
                pass
        return self._clock_ms()

    def _request(self, path: str, params: dict[str, Any]) -> tuple[Any | None, int]:
        """(body, server_ms). body is None when Twelve Data has no data for the range."""
        if not self.configured:
            raise ProviderNotConfiguredError(MISSING_KEY)
        attempt = 0
        while True:
            self.budget.acquire()  # waits for a per-minute slot; raises at the daily cap
            started = time.perf_counter()
            try:
                response = self._client.get(path, params=params, headers=self._headers)
            except httpx.TimeoutException as exc:
                if attempt < self._max_retries:
                    attempt += 1
                    self._sleep(0.5 * 2**attempt)
                    continue
                raise ProviderTimeoutError(
                    f"Twelve Data did not respond in time ({type(exc).__name__})."
                ) from None
            except httpx.TransportError as exc:
                if attempt < self._max_retries:
                    attempt += 1
                    self._sleep(0.5 * 2**attempt)
                    continue
                raise ProviderUnavailableError(
                    f"Could not connect to Twelve Data at {self.base_url} "
                    f"({type(exc).__name__}: {self._scrub(str(exc))})."
                ) from None

            status = response.status_code
            logger.info(
                "twelvedata request",
                extra={
                    "path": path,
                    "symbol": params.get("symbol"),
                    "interval": params.get("interval"),
                    "status_code": status,
                    "attempt": attempt + 1,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            server_ms = self._server_ms(response)
            try:
                body = response.json()
            except ValueError:
                body = None

            error = status != 200 or (isinstance(body, dict) and body.get("status") == "error")
            if not error:
                if body is None:
                    raise ProviderBadDataError("Twelve Data returned a non-JSON response.")
                return body, server_ms

            code = status
            message = ""
            if isinstance(body, dict):
                try:
                    code = int(body.get("code", status))
                except (TypeError, ValueError):
                    code = status
                message = self._scrub(str(body.get("message", "")))
            lower = message.lower()

            if code in (401, 403):
                raise ProviderAuthError(
                    f"Twelve Data rejected the API key (HTTP {code}). Check "
                    "SIGNALIQ_TWELVEDATA_API_KEY in apps/api/.env and restart the API.",
                    details={"http_status": code},
                )
            if code == 429:
                if "day" in lower or "daily" in lower:
                    self.budget.mark_day_exhausted()
                    raise ProviderDailyLimitError(
                        "Twelve Data says today's API credits are used up. They reset at "
                        "00:00 UTC. Cached candles are still served.",
                        retry_after_s=60,
                    )
                # Minute credits used up (e.g. the key is also used elsewhere): wait for
                # the next minute on Twelve Data's clock, then retry (bounded).
                wait_ms = 60_000 - server_ms % 60_000 + 1_000
                self.budget.block_until(self._clock_ms() + wait_ms)
                if attempt < self._max_retries:
                    attempt += 1
                    continue
                raise ProviderRateLimitedError(
                    "Twelve Data's per-minute limit was reached. Try again shortly.",
                    retry_after_s=max(1, wait_ms // 1000),
                )
            if code == 404 and "data not found" in lower:
                return None, server_ms
            if code >= 500 and attempt < self._max_retries:
                attempt += 1
                self._sleep(0.5 * 2**attempt)
                continue
            if code >= 500:
                raise ProviderUnavailableError(
                    f"Twelve Data is unavailable (HTTP {code}).", details={"http_status": code}
                )
            raise ProviderError(
                f"Twelve Data returned an error (HTTP {code}): {message or 'no message'}",
                details={"http_status": code},
            )

    # -- data --------------------------------------------------------------------

    def get_latest_price(self, symbol: str) -> PriceQuote:
        pair = self.provider_symbol(symbol)
        body, _ = self._request("/price", {"symbol": pair})
        try:
            if body is None:
                raise ValueError("no data")
            price = Decimal(str(body["price"]))
            if not price.is_finite() or price <= 0:
                raise ValueError(f"price {body['price']!r}")
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise ProviderBadDataError(f"Twelve Data price response was malformed: {exc}") from None
        return PriceQuote(
            symbol=symbol,
            provider_symbol=pair,
            price=price,
            fetched_at_ms=self._clock_ms(),
            source=self.source(symbol),
        )

    def _series(self, pair: str, timeframe: Timeframe, start: int, end: int) -> tuple[list, int]:
        """Raw rows (open_ms, o, h, l, c, volume) for [start, end], newest pages first.

        A capped page holds the LATEST `PAGE_SIZE` rows up to end_date, so pages walk
        backwards: the next end_date is one step before the earliest row received.
        """
        step = timeframe.ms
        rows: list[tuple] = []
        server_ms = self._clock_ms()
        cursor_end = end
        max_pages = (end - start) // step // PAGE_SIZE + 3
        for _ in range(max_pages):
            body, server_ms = self._request(
                "/time_series",
                {
                    "symbol": pair,
                    "interval": _INTERVALS[timeframe],
                    "timezone": "UTC",
                    "order": "asc",
                    "outputsize": PAGE_SIZE,
                    "start_date": _fmt(start),
                    "end_date": _fmt(cursor_end),
                },
            )
            if body is None:
                break  # no data in this range (before the start of history)
            values = body.get("values") if isinstance(body, dict) else None
            meta_symbol = (body.get("meta") or {}).get("symbol") if isinstance(body, dict) else None
            if not isinstance(values, list) or (meta_symbol and meta_symbol != pair):
                raise ProviderBadDataError(f"Twelve Data time_series response for {pair} was malformed.")
            if not values:
                break
            earliest = None
            for v in values:
                try:
                    t = _parse_dt(v["datetime"])
                    vol = float(v["volume"]) if v.get("volume") not in (None, "") else math.nan
                    rows.append((t, v["open"], v["high"], v["low"], v["close"], vol))
                except (KeyError, TypeError, ValueError) as exc:
                    raise ProviderBadDataError(f"Twelve Data candle row was malformed: {exc}") from None
                earliest = t if earliest is None else min(earliest, t)
            if len(values) < PAGE_SIZE or earliest is None or earliest <= start:
                break
            cursor_end = earliest - step
        else:
            raise ProviderBadDataError("Twelve Data pagination did not finish; stopped to be safe.")
        return rows, server_ms

    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start_ms: int | None = None,
        end_ms: int | None = None,
        limit: int | None = 1000,
    ) -> CandleFetch:
        pair = self.provider_symbol(symbol)
        calendar = calendar_for(symbol)
        if timeframe in (Timeframe.H4, Timeframe.D1):
            return self._aggregated(pair, calendar, timeframe, start_ms, end_ms, limit)

        step = timeframe.ms
        # The local clock only bounds the request; closed-ness uses Twelve Data's clock.
        last_closed = last_closed_open_time(self._clock_ms(), timeframe)
        end = last_closed if end_ms is None else min(align_down(end_ms, timeframe), last_closed)
        if start_ms is None:
            if limit is None:
                raise ValueError("get_candles needs start_ms or limit")
            start = calendar.window_start(end, timeframe, limit)
        else:
            start = align_up(start_ms, timeframe)
        if start > end:
            return CandleFetch(empty_frame(), start, end, self._clock_ms())

        raw, server_ms = self._series(pair, timeframe, start, end)
        rows = [
            r
            for r in raw
            if start <= r[0] <= end
            and r[0] + step <= server_ms  # never keep the in-progress candle
            and calendar.in_session(r[0], timeframe)  # drop weekend filler
        ]
        covered_end = min(end, last_closed_open_time(server_ms, timeframe))
        frame = frame_from_rows(rows).drop_duplicates("open_time", keep="last")
        frame = validate_candles(frame, timeframe)
        if limit is not None and len(frame) > limit:
            frame = frame.iloc[-limit:].reset_index(drop=True)
            start = int(frame["open_time"].iloc[0])
        return CandleFetch(frame, start, covered_end, server_ms)

    def _bucket_bounds(
        self, calendar: SessionCalendar, timeframe: Timeframe
    ) -> Callable[[int], tuple[int, int]]:
        if timeframe == Timeframe.D1:
            assert isinstance(calendar, WeeklySession)
            return calendar.trading_day_bounds
        return lambda label: (label, label + timeframe.ms)

    def _bucket_labels(
        self, calendar: SessionCalendar, timeframe: Timeframe, open_ms: pd.Series
    ) -> pd.Series:
        if timeframe == Timeframe.D1:
            assert isinstance(calendar, WeeklySession)
            shift = pd.Timedelta(hours=24 - calendar.day_end.hour)
            local = pd.to_datetime(open_ms, unit="ms", utc=True).dt.tz_convert(NEW_YORK)
            trading_date = (local + shift).dt.tz_localize(None).dt.normalize()
            epoch = pd.Timestamp("1970-01-01")
            return ((trading_date - epoch) // pd.Timedelta(milliseconds=1)).astype("int64")
        return (open_ms // timeframe.ms) * timeframe.ms

    def _aggregated(
        self,
        pair: str,
        calendar: SessionCalendar,
        timeframe: Timeframe,
        start_ms: int | None,
        end_ms: int | None,
        limit: int | None,
    ) -> CandleFetch:
        """H4 / D1 built from closed H1 candles (see module doc).

        H4: fixed UTC 4-hour buckets (00, 04, ... 20 UTC), the same grid as Binance.
        D1: New York trading days (17:00 -> 17:00 New York), labelled 00:00 UTC.
        """
        if timeframe == Timeframe.D1 and not isinstance(calendar, WeeklySession):
            raise ProviderBadDataError("Daily aggregation needs a weekly session calendar.")
        step = timeframe.ms
        bounds = self._bucket_bounds(calendar, timeframe)
        now = self._clock_ms()
        if timeframe == Timeframe.D1:
            last_closed = utc_midnight_ms(calendar.trading_date(now)) - DAY_MS
        else:
            last_closed = last_closed_open_time(now, timeframe)
        while bounds(last_closed)[1] > now:
            last_closed -= step
        end = last_closed if end_ms is None else min(align_down(end_ms, timeframe), last_closed)
        if start_ms is None:
            if limit is None:
                raise ValueError("get_candles needs start_ms or limit")
            start = calendar.window_start(end, timeframe, limit)
        else:
            start = align_up(start_ms, timeframe)
        if start > end:
            return CandleFetch(empty_frame(), start, end, now)

        h1_start = bounds(start)[0]
        h1_end = bounds(end)[1] - H1_MS
        raw, server_ms = self._series(pair, Timeframe.H1, h1_start, h1_end)
        rows = [
            r
            for r in raw
            if h1_start <= r[0] <= h1_end
            and r[0] + H1_MS <= server_ms
            and calendar.in_session(r[0], Timeframe.H1)
        ]
        while end >= start and bounds(end)[1] > server_ms:
            end -= step
        if not rows or end < start:
            return CandleFetch(empty_frame(), start, max(end, start - step), server_ms)

        h1 = validate_candles(
            frame_from_rows(rows).drop_duplicates("open_time", keep="last"), Timeframe.H1
        )
        h1["label"] = self._bucket_labels(calendar, timeframe, h1["open_time"])
        bars = (
            h1.groupby("label", sort=True)
            .agg(
                open=("open", "first"),
                high=("high", "max"),
                low=("low", "min"),
                close=("close", "last"),
                volume=("volume", lambda s: s.sum(min_count=1)),
                first_h1=("open_time", "min"),
            )
            .reset_index()
        )
        bars = bars[
            (bars["label"] >= start)
            & (bars["label"] <= end)
            & bars["label"].map(lambda t: calendar.in_session(int(t), timeframe))
        ]
        # If history starts part-way through the first bucket, that bar is partial: drop it.
        if len(bars):
            first = bars.iloc[0]
            b0, b1 = bounds(int(first["label"]))
            first_slot = next(
                (t for t in range(b0, b1, H1_MS) if calendar.in_session(t, Timeframe.H1)), b0
            )
            if int(first["first_h1"]) > first_slot and int(first["label"]) > start:
                bars = bars.iloc[1:]
        frame = bars.rename(columns={"label": "open_time"})[
            ["open_time", "open", "high", "low", "close", "volume"]
        ]
        frame = validate_candles(frame.reset_index(drop=True), timeframe)
        if limit is not None and len(frame) > limit:
            frame = frame.iloc[-limit:].reset_index(drop=True)
            start = int(frame["open_time"].iloc[0])
        return CandleFetch(frame, start, end, server_ms)
