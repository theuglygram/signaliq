from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal

import pandas as pd

from app.market.timeframes import Timeframe


@dataclass(frozen=True)
class SourceInfo:
    provider: str
    market: str
    quote_currency: str
    label: str
    caveat: str


@dataclass(frozen=True)
class PriceQuote:
    symbol: str
    provider_symbol: str
    price: Decimal
    fetched_at_ms: int
    source: SourceInfo


@dataclass(frozen=True)
class CandleFetch:
    """Closed candles plus the range the provider authoritatively answered for.

    `covered_start`..`covered_end` are candle open times. Any open time in that
    range that is not in `frame` does not exist at the provider (an exchange gap),
    so a cache may remember the whole range as fetched.
    """

    frame: pd.DataFrame
    covered_start: int
    covered_end: int
    server_time_ms: int


class MarketDataProvider(ABC):
    name: str
    # Seconds a fetched latest price may be reused (providers with tight quotas use more).
    price_ttl_s: float | None = None

    @property
    def configured(self) -> bool:
        """False when a required setting (e.g. an API key) is missing."""
        return True

    def not_configured_message(self) -> str | None:
        return None

    def unavailable_reason(self, symbol: str) -> str | None:
        """Why a symbol this provider would normally serve is not available, if so."""
        return None

    def usage(self) -> object | None:
        """Request budget usage, for providers with quotas."""
        return None

    @abstractmethod
    def supported_symbols(self) -> tuple[str, ...]:
        """Canonical symbols (e.g. "BTCUSD") this provider serves."""

    @abstractmethod
    def provider_symbol(self, symbol: str) -> str:
        """The provider's own ticker for a canonical symbol (e.g. "BTCUSDT")."""

    @abstractmethod
    def source(self, symbol: str) -> SourceInfo:
        """Where the data comes from, including caveats for the user."""

    @abstractmethod
    def get_latest_price(self, symbol: str) -> PriceQuote: ...

    @abstractmethod
    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start_ms: int | None = None,
        end_ms: int | None = None,
        limit: int | None = 1000,
    ) -> CandleFetch:
        """CLOSED candles only, ascending by open time.

        - start_ms/end_ms bound candle open times (inclusive, UTC epoch ms).
        - With no start_ms, returns the most recent `limit` closed candles up to end_ms.
        - Implementations paginate; `limit=None` with a start returns the whole range.
        """
