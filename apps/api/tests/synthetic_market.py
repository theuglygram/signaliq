"""SYNTHETIC TEST FIXTURE: artificial markets for analysis tests. NOT market data.

Price follows   price(t) = base * exp(drift * hours) * (1 + amp * sin(2*pi*t / cycle))
where hours is measured from `now`, so the latest price is about `base`. The path is a
function of TIME (not candle index), so every timeframe sees the same market, and each
candle's OHLC is sampled from the path inside its own time span. Deterministic.

Kinds: "up" (drift > 0), "down" (drift < 0), "range" (no drift). Never used outside tests.
"""

import math
from decimal import Decimal
from pathlib import Path

from app.market.cache import CandleCache
from app.market.candles import frame_from_rows, validate_candles
from app.market.providers.base import (
    CandleFetch,
    MarketDataProvider,
    PriceQuote,
    SourceInfo,
)
from app.market.service import MarketDataService
from app.market.timeframes import Timeframe, align_down, align_up, last_closed_open_time

HOUR = 3_600_000
NOW = 1_796_133_600_000 + 30 * 60_000  # 30 min into an hour (UTC)

SOURCE = SourceInfo(
    provider="synthetic",
    market="test",
    quote_currency="USDT",
    label="SYNTHETIC TEST DATA",
    caveat="Synthetic test fixture, not market data.",
)

_DRIFT = {"up": 1.6e-4, "down": -1.6e-4, "range": 0.0}  # per hour (~0.4%/day)


class SyntheticProvider(MarketDataProvider):
    name = "synthetic"

    def __init__(
        self,
        kind: str = "up",
        *,
        base: float = 60_000.0,
        amp: float = 0.002,
        cycle_hours: float = 48.0,
        now: int = NOW,
        listing_ms: int | None = None,
    ) -> None:
        self.kind = kind
        self.base = base
        self.drift = _DRIFT[kind]
        self.amp = amp
        self.cycle_ms = cycle_hours * HOUR
        self.now = now
        self.listing_ms = listing_ms
        self.calls = 0

    def path(self, t_ms: float) -> float:
        hours = (t_ms - self.now) / HOUR
        wave = 1 + self.amp * math.sin(2 * math.pi * t_ms / self.cycle_ms)
        return self.base * math.exp(self.drift * hours) * wave

    def supported_symbols(self) -> tuple[str, ...]:
        return ("BTCUSD", "ETHUSD")

    def provider_symbol(self, symbol: str) -> str:
        return symbol + "T"

    def source(self, symbol: str) -> SourceInfo:
        return SOURCE

    def get_latest_price(self, symbol: str) -> PriceQuote:
        self.calls += 1
        price = Decimal(str(round(self.path(self.now), 2)))
        return PriceQuote(symbol, self.provider_symbol(symbol), price, self.now, SOURCE)

    def candle(self, open_time: int, step: int) -> tuple:
        samples = [self.path(open_time + step * k / 16) for k in range(17)]
        o, c = samples[0], samples[-1]
        return (
            open_time,
            round(o, 2),
            round(max(samples) * 1.0002, 2),
            round(min(samples) * 0.9998, 2),
            round(c, 2),
            100.0 + 20 * math.sin(open_time / step),
        )

    def get_candles(self, symbol, timeframe, start_ms=None, end_ms=None, limit=1000):
        self.calls += 1
        step = timeframe.ms
        last = last_closed_open_time(self.now, timeframe)
        end = last if end_ms is None else min(align_down(end_ms, timeframe), last)
        start = end - (limit - 1) * step if start_ms is None else align_up(start_ms, timeframe)
        first = start if self.listing_ms is None else max(start, align_up(self.listing_ms, timeframe))
        rows = [self.candle(t, step) for t in range(first, end + 1, step)] if first <= end else []
        frame = validate_candles(frame_from_rows(rows), timeframe)
        return CandleFetch(frame, start, end, self.now)


def synthetic_service(tmp_path: Path, kind: str = "up", **kwargs) -> MarketDataService:
    provider = SyntheticProvider(kind, **kwargs)
    return MarketDataService(
        provider, CandleCache(tmp_path / f"{kind}.db"), clock_ms=lambda: provider.now
    )


def h1_frame(kind: str = "up", n: int = 300, **kwargs):
    """SYNTHETIC H1 candles ending at the last closed hour (for structure unit tests)."""
    p = SyntheticProvider(kind, **kwargs)
    return p.get_candles("BTCUSD", Timeframe.H1, limit=n).frame
