"""Market data service: providers + candle cache + short-TTL price cache.

Routing: each instrument is served by the provider whose supported_symbols() include
it (BTC/ETH -> Binance, XAU/GBP/EUR -> Twelve Data). Instruments without a provider
are "not connected" and get no data.

Rate-limit protection:
- Latest prices are reused for the provider's `price_ttl_s` (Binance 5 s, Twelve Data
  60 s by default). While a market is closed, a price fetched after the close is reused
  until it reopens.
- Candles already in the cache are served without any network call; only
  never-fetched open-time ranges are requested from the provider.
- Request windows are sized by the session calendar, so a weekend inside the window
  does not cost an extra request.
- One lock per (symbol, timeframe) so concurrent requests don't fetch twice.
"""

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import pandas as pd

from app.instruments import INSTRUMENTS, lookup_instrument
from app.market.cache import CandleCache
from app.market.candles import count_missing, empty_frame
from app.market.errors import MarketNotConnectedError, ProviderError, UnknownSymbolError
from app.market.providers.base import MarketDataProvider, PriceQuote, SourceInfo
from app.market.sessions import CALENDARS, MarketState, SessionCalendar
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
        providers: MarketDataProvider | Sequence[MarketDataProvider],
        cache: CandleCache,
        *,
        price_ttl_s: float = 5.0,
        clock_ms: Callable[[], int] = _now_ms,
    ) -> None:
        self.providers: tuple[MarketDataProvider, ...] = (
            (providers,) if isinstance(providers, MarketDataProvider) else tuple(providers)
        )
        # The first provider; kept for callers and tests that only use one.
        self.provider = self.providers[0]
        self.cache = cache
        self.price_ttl_ms = int(price_ttl_s * 1000)
        self._clock_ms = clock_ms
        self._prices: dict[str, PriceQuote] = {}
        self._price_lock = threading.Lock()
        self._candle_locks: dict[tuple[str, Timeframe], threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self.healths: dict[str, ProviderHealth] = {
            p.name: ProviderHealth() for p in self.providers
        }
        self.health = self.healths[self.provider.name]

    # -- routing -------------------------------------------------------------------

    def route(self, symbol: str) -> MarketDataProvider | None:
        """The provider serving a canonical symbol, or None if none does."""
        for p in self.providers:
            if symbol in p.supported_symbols():
                return p
        return None

    def provider_named(self, name: str) -> MarketDataProvider | None:
        return next((p for p in self.providers if p.name == name), None)

    def not_connected_reason(self, symbol: str) -> str:
        inst = lookup_instrument(symbol)
        named = self.provider_named(inst.provider) if inst else None
        reason = named.unavailable_reason(symbol) if named else None
        return reason or "No market-data provider is connected for this instrument."

    def provider_for(self, raw_symbol: str) -> MarketDataProvider:
        provider = self.route(self.resolve_symbol(raw_symbol))
        assert provider is not None  # resolve_symbol guarantees a route
        return provider

    def calendar(self, symbol: str) -> SessionCalendar:
        inst = lookup_instrument(symbol)
        return CALENDARS[inst.session if inst else "24x7"]

    def market_state(self, symbol: str) -> MarketState:
        return self.calendar(symbol).state(self._clock_ms())

    def now_ms(self) -> int:
        return self._clock_ms()

    # -- helpers -------------------------------------------------------------------

    def resolve_symbol(self, raw: str) -> str:
        inst = lookup_instrument(raw)
        if inst is None:
            raise UnknownSymbolError(
                f"Unknown symbol '{raw}'. Supported: "
                f"{', '.join(i.symbol for i in INSTRUMENTS)}."
            )
        if self.route(inst.symbol) is None:
            raise MarketNotConnectedError(
                f"{inst.symbol}: {self.not_connected_reason(inst.symbol)}",
                details={"symbol": inst.symbol},
            )
        return inst.symbol

    def _track(self, provider: MarketDataProvider, fn: Callable[[], object]):
        health = self.healths[provider.name]
        try:
            result = fn()
        except ProviderError as exc:
            health.last_error_code = exc.code
            health.last_error_message = exc.message
            health.last_error_ms = self._clock_ms()
            raise
        health.last_success_ms = self._clock_ms()
        return result

    def _lock_for(self, symbol: str, timeframe: Timeframe) -> threading.Lock:
        with self._locks_guard:
            return self._candle_locks.setdefault((symbol, timeframe), threading.Lock())

    # -- prices --------------------------------------------------------------------

    def latest_price(self, raw_symbol: str) -> PriceResult:
        symbol = self.resolve_symbol(raw_symbol)
        provider = self.provider_for(symbol)
        ttl_ms = (
            int(provider.price_ttl_s * 1000)
            if provider.price_ttl_s is not None
            else self.price_ttl_ms
        )
        with self._price_lock:
            now = self._clock_ms()
            cached = self._prices.get(symbol)
            if cached:
                age = now - cached.fetched_at_ms
                closed_since = self.calendar(symbol).state(now).closed_since_ms
                fetched_after_close = (
                    closed_since is not None and cached.fetched_at_ms >= closed_since
                )
                if age < ttl_ms or fetched_after_close:
                    return PriceResult(cached, cached=True, age_ms=age)
            quote = self._track(provider, lambda: provider.get_latest_price(symbol))
            self._prices[symbol] = quote
            return PriceResult(quote, cached=False, age_ms=0)

    # -- candles -------------------------------------------------------------------

    def candles(self, raw_symbol: str, timeframe: Timeframe, limit: int) -> CandleResult:
        """The most recent `limit` CLOSED candles, served from cache where possible."""
        if limit < 1:
            raise ValueError("limit must be >= 1")
        symbol = self.resolve_symbol(raw_symbol)
        provider = self.provider_for(symbol)
        calendar = self.calendar(symbol)
        step = timeframe.ms
        end = last_closed_open_time(self._clock_ms() - _CLOCK_MARGIN_MS, timeframe)
        # Size the window by expected candles, so a weekend doesn't force extra rounds.
        start = calendar.window_start(end, timeframe, limit)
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
                    if calendar.expected_count(a, b, timeframe) == 0:
                        # Entirely inside a market closure: nothing can exist there, so
                        # remember it as covered without spending a request.
                        self.cache.store(symbol, timeframe, empty_frame(), a, b)
                        continue
                    fetch = self._track(
                        provider,
                        lambda a=a, b=b: provider.get_candles(
                            symbol, timeframe, start_ms=a, end_ms=b, limit=None
                        ),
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
                # Gaps left us short: look further back.
                fetch_before = start
                start -= (limit - len(frame) + _EXTENSION_PADDING) * step

        frame = frame.iloc[-limit:].reset_index(drop=True)
        return CandleResult(
            symbol=symbol,
            provider_symbol=provider.provider_symbol(symbol),
            timeframe=timeframe,
            frame=frame,
            source=provider.source(symbol),
            missing_candles=count_missing(frame, timeframe, calendar),
            provider_calls=calls,
        )

    def coverage(self, raw_symbol: str) -> list[TimeframeCoverage]:
        """What is cached locally per timeframe. Never calls the provider."""
        symbol = self.resolve_symbol(raw_symbol)
        calendar = self.calendar(symbol)
        out = []
        for tf in Timeframe:
            count, first, last = self.cache.summary(symbol, tf)
            expected = calendar.expected_count(first, last, tf) if count else 0
            out.append(
                TimeframeCoverage(
                    timeframe=tf,
                    count=count,
                    first_open_time=first,
                    last_open_time=last,
                    missing_candles=max(0, expected - count),
                    ranges=len(self.cache.coverage(symbol, tf)),
                )
            )
        return out
