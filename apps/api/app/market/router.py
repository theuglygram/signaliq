import threading
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app.config import Settings, get_settings
from app.instruments import INSTRUMENTS
from app.market.cache import CandleCache
from app.market.providers.base import SourceInfo
from app.market.providers.binance import BinanceProvider
from app.market.service import MarketDataService
from app.market.timeframes import Timeframe

MAX_CANDLES_PER_REQUEST = 10_000

router = APIRouter(prefix="/markets", tags=["markets"])
_build_lock = threading.Lock()


def build_market_service(settings: Settings) -> MarketDataService:
    provider = BinanceProvider(settings.binance_base_url, timeout_s=settings.binance_timeout_s)
    cache = CandleCache(settings.cache_dir / "candles.db")
    return MarketDataService(provider, cache, price_ttl_s=settings.price_ttl_s)


def get_market_service(request: Request) -> MarketDataService:
    """Built lazily so app startup (and unrelated tests) never touch the network or disk."""
    state = request.app.state
    if getattr(state, "market_service", None) is None:
        with _build_lock:
            if getattr(state, "market_service", None) is None:
                settings: Settings = getattr(state, "settings", None) or get_settings()
                state.market_service = build_market_service(settings)
    return state.market_service


ServiceDep = Annotated[MarketDataService, Depends(get_market_service)]


def iso(ms: int | None) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


# -- response models -----------------------------------------------------------------


class Source(BaseModel):
    provider: str
    market: str
    quote_currency: str
    label: str
    caveat: str

    @classmethod
    def of(cls, s: SourceInfo) -> "Source":
        return cls(
            provider=s.provider,
            market=s.market,
            quote_currency=s.quote_currency,
            label=s.label,
            caveat=s.caveat,
        )


class ProviderStatus(BaseModel):
    name: str
    base_url: str | None = None
    last_success_at: str | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None
    last_error_at: str | None = None


class MarketInfo(BaseModel):
    symbol: str
    display_name: str
    status: str  # "connected" | "not_connected"
    message: str | None = None
    provider_symbol: str | None = None
    source: Source | None = None
    timeframes: list[Timeframe] = []


class MarketsResponse(BaseModel):
    provider: ProviderStatus
    instruments: list[MarketInfo]


class PriceResponse(BaseModel):
    symbol: str
    provider_symbol: str
    price: float
    fetched_at: str
    fetched_at_ms: int
    cached: bool
    age_seconds: float
    source: Source


class CandleOut(BaseModel):
    open_time: int
    open: float
    high: float
    low: float
    close: float
    volume: float


class CandlesResponse(BaseModel):
    symbol: str
    provider_symbol: str
    timeframe: Timeframe
    closed_only: bool = True
    count: int
    first_open_time: int | None
    last_open_time: int | None
    first_open_at: str | None
    last_open_at: str | None
    missing_candles: int
    source: Source
    candles: list[CandleOut]


class TimeframeCoverageOut(BaseModel):
    timeframe: Timeframe
    count: int
    first_open_time: int | None
    last_open_time: int | None
    first_open_at: str | None
    last_open_at: str | None
    missing_candles: int
    ranges: int


class CoverageResponse(BaseModel):
    symbol: str
    provider_symbol: str
    source: Source
    timeframes: list[TimeframeCoverageOut]


# -- routes ----------------------------------------------------------------------------


@router.get("", response_model=MarketsResponse)
def list_markets(service: ServiceDep) -> MarketsResponse:
    provider = service.provider
    supported = set(provider.supported_symbols())
    h = service.health
    instruments = []
    for inst in INSTRUMENTS:
        if inst.symbol in supported:
            instruments.append(
                MarketInfo(
                    symbol=inst.symbol,
                    display_name=inst.display_name,
                    status="connected",
                    provider_symbol=provider.provider_symbol(inst.symbol),
                    source=Source.of(provider.source(inst.symbol)),
                    timeframes=list(Timeframe),
                )
            )
        else:
            instruments.append(
                MarketInfo(
                    symbol=inst.symbol,
                    display_name=inst.display_name,
                    status="not_connected",
                    message="Not connected yet. No market data is available for this instrument.",
                )
            )
    return MarketsResponse(
        provider=ProviderStatus(
            name=provider.name,
            base_url=getattr(provider, "base_url", None),
            last_success_at=iso(h.last_success_ms),
            last_error_code=h.last_error_code,
            last_error_message=h.last_error_message,
            last_error_at=iso(h.last_error_ms),
        ),
        instruments=instruments,
    )


@router.get("/{symbol}/price", response_model=PriceResponse)
def latest_price(
    symbol: str, service: ServiceDep
) -> PriceResponse:
    result = service.latest_price(symbol)
    q = result.quote
    return PriceResponse(
        symbol=q.symbol,
        provider_symbol=q.provider_symbol,
        price=float(q.price),
        fetched_at=iso(q.fetched_at_ms) or "",
        fetched_at_ms=q.fetched_at_ms,
        cached=result.cached,
        age_seconds=round(result.age_ms / 1000, 3),
        source=Source.of(q.source),
    )


@router.get("/{symbol}/candles", response_model=CandlesResponse)
def candles(
    symbol: str,
    service: ServiceDep,
    timeframe: Annotated[Timeframe, Query()] = Timeframe.H1,
    limit: Annotated[int, Query(ge=1, le=MAX_CANDLES_PER_REQUEST)] = 500,
) -> CandlesResponse:
    result = service.candles(symbol, timeframe, limit)
    df = result.frame
    first = int(df["open_time"].iloc[0]) if len(df) else None
    last = int(df["open_time"].iloc[-1]) if len(df) else None
    return CandlesResponse(
        symbol=result.symbol,
        provider_symbol=result.provider_symbol,
        timeframe=timeframe,
        count=len(df),
        first_open_time=first,
        last_open_time=last,
        first_open_at=iso(first),
        last_open_at=iso(last),
        missing_candles=result.missing_candles,
        source=Source.of(result.source),
        candles=[
            CandleOut(
                open_time=int(r.open_time),
                open=r.open,
                high=r.high,
                low=r.low,
                close=r.close,
                volume=r.volume,
            )
            for r in df.itertuples(index=False)
        ],
    )


@router.get("/{symbol}/coverage", response_model=CoverageResponse)
def coverage(
    symbol: str, service: ServiceDep
) -> CoverageResponse:
    """Closed candles already cached locally, per timeframe. No network calls."""
    rows = service.coverage(symbol)
    canonical = service.resolve_symbol(symbol)
    return CoverageResponse(
        symbol=canonical,
        provider_symbol=service.provider.provider_symbol(canonical),
        source=Source.of(service.provider.source(canonical)),
        timeframes=[
            TimeframeCoverageOut(
                timeframe=r.timeframe,
                count=r.count,
                first_open_time=r.first_open_time,
                last_open_time=r.last_open_time,
                first_open_at=iso(r.first_open_time),
                last_open_at=iso(r.last_open_time),
                missing_candles=r.missing_candles,
                ranges=r.ranges,
            )
            for r in rows
        ],
    )
