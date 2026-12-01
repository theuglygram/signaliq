"""Market data service: provider + candle cache + short-TTL price cache.

Rate-limit protection:
- Latest prices are reused for `price_ttl_s` seconds.
- Candles already in the cache are served without any network call; only
  never-fetched open-time ranges are requested from the provider.
- One lock per (symbol, timeframe) so concurrent requests don't fetch twice.
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from app.instruments import lookup_instrument
from app.market.cache import CandleCache
from app.market.candles import count_missing
from app.market.errors import MarketNotConnectedError, ProviderError, UnknownSymbolError
from app.market.providers.base import MarketDataProvider, PriceQuote, SourceInfo
from app.market.timeframes import Timeframe, last_closed_open_time

# The local clock only chooses the request window; closed-ness is decided by the
# provider's clock. The margin keeps a slightly fast PC clock from asking for a
# candle that has not closed yet.
_CLOCK_MARGIN_MS = 2_000
# When gaps leave us short of `limit`, look back this many extra candles per round.
_EXTENSION_PADDING = 100
_MAX_EXTENSION_ROUNDS = 5


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


@dataclass(frozen=True)
class PriceResult:
    quote: PriceQuote
    cached: bool
    age_ms: int


@dataclass(frozen=True)
class CandleResult:
    symbol: str
    provider_symbol: str
    timeframe: Timeframe
    frame: pd.DataFrame
    source: SourceInfo
    missing_candles: int
    provider_calls: int


@dataclass(frozen=True)
class TimeframeCoverage:
    timeframe: Timeframe
    count: int
    first_open_time: int | None
    last_open_time: int | None
    missing_candles: int
    ranges: int


@dataclass
class ProviderHealth:
    last_success_ms: int | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None
    last_error_ms: int | None = None


class MarketDataService:
    def __init__(
        self,
        provider: MarketDataProvider,
        cache: CandleCache,
        *,
        price_ttl_s: float = 5.0,
        clock_ms: Callable[[], int] = _now_ms,
    ) -> None:
        self.provider = provider
        self.cache = cache
        self.price_ttl_ms = int(price_ttl_s * 1000)
        self._clock_ms = clock_ms
        self._prices: dict[str, PriceQuote] = {}
        self._price_lock = threading.Lock()
        self._candle_locks: dict[tuple[str, Timeframe], threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self.health = ProviderHealth()

    # -- helpers -------------------------------------------------------------------

    def resolve_symbol(self, raw: str) -> str:
        inst = lookup_instrument(raw)
        if inst is None:
            raise UnknownSymbolError(
                f"Unknown symbol '{raw}'. Supported: BTCUSD, ETHUSD, EURUSD, XAUUSD, XAGUSD."
            )
        if inst.symbol not in self.provider.supported_symbols():
            raise MarketNotConnectedError(
                f"{inst.symbol} is not connected to a market-data provider yet. "
                "No data is available for it."
            )
        return inst.symbol

    def _track(self, fn: Callable[[], object]):
        try:
            result = fn()
        except ProviderError as exc:
            self.health.last_error_code = exc.code
            self.health.last_error_message = exc.message
            self.health.last_error_ms = self._clock_ms()
            raise
        self.health.last_success_ms = self._clock_ms()
        return result

    def _lock_for(self, symbol: str, timeframe: Timeframe) -> threading.Lock:
        with self._locks_guard:
            return self._candle_locks.setdefault((symbol, timeframe), threading.Lock())

    # -- prices --------------------------------------------------------------------

    def latest_price(self, raw_symbol: str) -> PriceResult:
        symbol = self.resolve_symbol(raw_symbol)
        with self._price_lock:
            now = self._clock_ms()
            cached = self._prices.get(symbol)
            if cached and now - cached.fetched_at_ms < self.price_ttl_ms:
                return PriceResult(cached, cached=True, age_ms=now - cached.fetched_at_ms)
            quote = self._track(lambda: self.provider.get_latest_price(symbol))
            self._prices[symbol] = quote
            return PriceResult(quote, cached=False, age_ms=0)

    # -- candles -------------------------------------------------------------------

    def candles(self, raw_symbol: str, timeframe: Timeframe, limit: int) -> CandleResult:
        """The most recent `limit` CLOSED candles, served from cache where possible."""
        if limit < 1:
            raise ValueError("limit must be >= 1")
        symbol = self.resolve_symbol(raw_symbol)
        step = timeframe.ms
        end = last_closed_open_time(self._clock_ms() - _CLOCK_MARGIN_MS, timeframe)
        start = end - (limit - 1) * step
        calls = 0

        with self._lock_for(symbol, timeframe):
            fetch_before: int | None = None  # in extension rounds, only fetch older data
            frame = pd.DataFrame()
            for round_no in range(_MAX_EXTENSION_ROUNDS + 1):
                for a, b in self.cache.missing_ranges(symbol, timeframe, start, end):
                    if fetch_before is not None and a >= fetch_before:
                        continue
                    if fetch_before is not None:
                        b = min(b, fetch_before - step)
                    fetch = self._track(
                        lambda a=a, b=b: self.provider.get_candles(
                            symbol, timeframe, start_ms=a, end_ms=b, limit=None
                        )
                    )
                    calls += 1
                    self.cache.store(
                        symbol, timeframe, fetch.frame, fetch.covered_start, fetch.covered_end
                    )

                frame = self.cache.load(symbol, timeframe, start, end)
                if len(frame) >= limit:
                    break
                if round_no > 0 and not (frame["open_time"] < fetch_before).any():
                    break  # nothing older exists (before listing, or a very long outage)
                # Exchange gaps left us short: look further back.
                fetch_before = start
                start -= (limit - len(frame) + _EXTENSION_PADDING) * step

        frame = frame.iloc[-limit:].reset_index(drop=True)
        return CandleResult(
            symbol=symbol,
            provider_symbol=self.provider.provider_symbol(symbol),
            timeframe=timeframe,
            frame=frame,
            source=self.provider.source(symbol),
            missing_candles=count_missing(frame, timeframe),
            provider_calls=calls,
        )

    def coverage(self, raw_symbol: str) -> list[TimeframeCoverage]:
        """What is cached locally per timeframe. Never calls the provider."""
        symbol = self.resolve_symbol(raw_symbol)
        out = []
        for tf in Timeframe:
            count, first, last = self.cache.summary(symbol, tf)
            expected = (last - first) // tf.ms + 1 if count else 0
            out.append(
                TimeframeCoverage(
                    timeframe=tf,
                    count=count,
                    first_open_time=first,
                    last_open_time=last,
                    missing_candles=expected - count,
                    ranges=len(self.cache.coverage(symbol, tf)),
                )
            )
        return out
