"""Binance public market data (no API key).

IMPORTANT CAVEAT: these are Binance SPOT prices for BTCUSDT/ETHUSDT, quoted in
USDT (a USD stablecoin). They can differ from a broker's BTC/USD or ETH/USD CFD
price because of spread, broker markup, the USDT/USD rate and CFD pricing. The
caveat is returned in every API response and shown in the UI.
"""

import logging
import time
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.market.candles import empty_frame, frame_from_rows, validate_candles
from app.market.errors import (
    ProviderBadDataError,
    ProviderError,
    ProviderGeoBlockedError,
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
from app.market.timeframes import Timeframe, align_down, align_up, last_closed_open_time

logger = logging.getLogger("signaliq.market.binance")

_SYMBOLS = {"BTCUSD": "BTCUSDT", "ETHUSD": "ETHUSDT"}
_INTERVALS = {
    Timeframe.M5: "5m",
    Timeframe.M15: "15m",
    Timeframe.H1: "1h",
    Timeframe.H4: "4h",
    Timeframe.D1: "1d",
}
PAGE_LIMIT = 1000  # Binance's maximum klines per request.
# Only wait out a 429 in-process if Binance asks for a very short pause.
_MAX_INLINE_RETRY_AFTER_S = 2

CAVEAT = (
    "Binance spot price in USDT (a USD stablecoin). It can differ from your broker's "
    "BTC/USD or ETH/USD CFD price because of spread, broker markup, the USDT/USD rate "
    "and CFD pricing."
)


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


class BinanceProvider(MarketDataProvider):
    name = "binance"

    def __init__(
        self,
        base_url: str = "https://api.binance.com",
        *,
        client: httpx.Client | None = None,
        timeout_s: float = 10.0,
        max_retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
        clock_ms: Callable[[], int] = _now_ms,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout_s, connect=5.0),
            headers={"User-Agent": "SignalIQ/0.1 (personal analysis tool)"},
        )
        self._max_retries = max_retries
        self._sleep = sleep
        self._clock_ms = clock_ms
        # When Binance rate-limits us, refuse to call it again until this time.
        self._blocked_until_ms = 0

    # -- metadata --------------------------------------------------------------

    def supported_symbols(self) -> tuple[str, ...]:
        return tuple(_SYMBOLS)

    def provider_symbol(self, symbol: str) -> str:
        try:
            return _SYMBOLS[symbol]
        except KeyError:
            raise UnknownSymbolError(f"Binance provider does not serve {symbol}.") from None

    def source(self, symbol: str) -> SourceInfo:
        return SourceInfo(
            provider="binance",
            market="spot",
            quote_currency="USDT",
            label="Binance spot, USDT",
            caveat=CAVEAT,
        )

    # -- HTTP --------------------------------------------------------------------

    def _request(self, path: str, params: dict[str, Any] | None = None) -> Any:
        now = self._clock_ms()
        if now < self._blocked_until_ms:
            wait_s = -(-(self._blocked_until_ms - now) // 1000)
            raise ProviderRateLimitedError(
                f"Binance asked us to slow down; not calling it again for {wait_s}s.",
                retry_after_s=wait_s,
            )

        attempt = 0
        while True:
            started = time.perf_counter()
            try:
                response = self._client.get(path, params=params)
            except httpx.TimeoutException as exc:
                if attempt < self._max_retries:
                    attempt += 1
                    self._sleep(0.5 * 2**attempt)
                    continue
                raise ProviderTimeoutError(
                    f"Binance did not respond in time ({type(exc).__name__})."
                ) from exc
            except httpx.TransportError as exc:
                if attempt < self._max_retries:
                    attempt += 1
                    self._sleep(0.5 * 2**attempt)
                    continue
                raise ProviderUnavailableError(
                    f"Could not connect to Binance at {self.base_url}: {exc}"
                ) from exc

            status = response.status_code
            logger.info(
                "binance request",
                extra={
                    "path": path,
                    "status_code": status,
                    "attempt": attempt + 1,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )

            if status == 200:
                try:
                    return response.json()
                except ValueError as exc:
                    raise ProviderBadDataError("Binance returned a non-JSON response.") from exc

            if status in (429, 418):
                retry_after = _retry_after_seconds(response, default=60 if status == 429 else 300)
                self._blocked_until_ms = self._clock_ms() + retry_after * 1000
                if (
                    status == 429
                    and retry_after <= _MAX_INLINE_RETRY_AFTER_S
                    and attempt < self._max_retries
                ):
                    attempt += 1
                    self._sleep(retry_after)
                    self._blocked_until_ms = 0
                    continue
                what = (
                    "temporarily banned this IP (HTTP 418)"
                    if status == 418
                    else "rate-limited this IP (HTTP 429)"
                )
                raise ProviderRateLimitedError(
                    f"Binance {what}. Try again in {retry_after}s.",
                    retry_after_s=retry_after,
                )

            if status in (451, 403):
                raise ProviderGeoBlockedError(
                    f"Binance refused requests from this location (HTTP {status}). "
                    "Try SIGNALIQ_BINANCE_BASE_URL=https://data-api.binance.vision.",
                    details={"http_status": status, "base_url": self.base_url},
                )

            if status >= 500 and attempt < self._max_retries:
                attempt += 1
                self._sleep(0.5 * 2**attempt)
                continue

            raise ProviderError(
                f"Binance returned HTTP {status}: {_binance_message(response)}",
                details={"http_status": status},
            )

    # -- data --------------------------------------------------------------------

    def server_time_ms(self) -> int:
        body = self._request("/api/v3/time")
        try:
            return int(body["serverTime"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderBadDataError("Binance server time response was malformed.") from exc

    def get_latest_price(self, symbol: str) -> PriceQuote:
        pair = self.provider_symbol(symbol)
        body = self._request("/api/v3/ticker/price", {"symbol": pair})
        try:
            if body["symbol"] != pair:
                raise ValueError(f"asked for {pair}, got {body['symbol']}")
            price = Decimal(body["price"])
            if not price.is_finite() or price <= 0:
                raise ValueError(f"price {body['price']!r}")
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise ProviderBadDataError(f"Binance price response was malformed: {exc}") from exc
        return PriceQuote(
            symbol=symbol,
            provider_symbol=pair,
            price=price,
            fetched_at_ms=self._clock_ms(),
            source=self.source(symbol),
        )

    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start_ms: int | None = None,
        end_ms: int | None = None,
        limit: int | None = 1000,
    ) -> CandleFetch:
        pair = self.provider_symbol(symbol)
        interval = _INTERVALS[timeframe]
        step = timeframe.ms

        # "Closed" is decided by Binance's clock, never ours.
        server_now = self.server_time_ms()
        last_closed = last_closed_open_time(server_now, timeframe)
        end = last_closed if end_ms is None else min(align_down(end_ms, timeframe), last_closed)
        if start_ms is None:
            if limit is None:
                raise ValueError("get_candles needs start_ms or limit")
            start = end - (limit - 1) * step
        else:
            start = align_up(start_ms, timeframe)
        if start > end:
            return CandleFetch(empty_frame(), start, end, server_now)

        rows: list[tuple] = []
        cursor = start
        max_pages = (end - start) // step // PAGE_LIMIT + 2
        for _ in range(max_pages):
            page = self._request(
                "/api/v3/klines",
                {
                    "symbol": pair,
                    "interval": interval,
                    "startTime": cursor,
                    "endTime": end,
                    "limit": PAGE_LIMIT,
                },
            )
            if not isinstance(page, list):
                raise ProviderBadDataError("Binance klines response was not a list.")
            if not page:
                break
            for k in page:
                try:
                    open_time, close_time = int(k[0]), int(k[6])
                except (IndexError, TypeError, ValueError) as exc:
                    raise ProviderBadDataError("Binance kline row was malformed.") from exc
                # Never keep an unfinished candle.
                if start <= open_time <= end and close_time < server_now:
                    rows.append((open_time, k[1], k[2], k[3], k[4], k[5]))
            last_open = int(page[-1][0])
            if len(page) < PAGE_LIMIT or last_open >= end:
                break
            cursor = last_open + step
        else:
            raise ProviderBadDataError("Binance pagination did not finish; stopped to be safe.")

        frame = frame_from_rows(rows)
        frame = frame.drop_duplicates("open_time", keep="last")
        frame = validate_candles(frame, timeframe)
        if limit is not None and len(frame) > limit:
            frame = frame.iloc[-limit:].reset_index(drop=True)
            start = int(frame["open_time"].iloc[0])
        return CandleFetch(frame, start, end, server_now)


def _retry_after_seconds(response: httpx.Response, default: int) -> int:
    try:
        return max(1, int(response.headers.get("Retry-After", default)))
    except ValueError:
        return default


def _binance_message(response: httpx.Response) -> str:
    try:
        body = response.json()
        return str(body.get("msg") or body)
    except ValueError:
        return response.text[:200] or "no body"
