import math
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
from app.market.providers.twelvedata import TwelveDataProvider
from app.market.ratelimit import BudgetUsage, RequestBudget
from app.market.service import MarketDataService
from app.market.sessions import MarketState
from app.market.timeframes import Timeframe

MAX_CANDLES_PER_REQUEST = 10_000

router = APIRouter(prefix="/markets", tags=["markets"])
_build_lock = threading.Lock()


def build_market_service(settings: Settings) -> MarketDataService:
    binance = BinanceProvider(settings.binance_base_url, timeout_s=settings.binance_timeout_s)
    key = settings.twelvedata_api_key.get_secret_value() if settings.twelvedata_api_key else None
    twelvedata = TwelveDataProvider(
        key,
        RequestBudget(
            settings.cache_dir / "provider_usage.db",
            "twelvedata",
            per_minute=settings.twelvedata_per_minute,
            per_day=settings.twelvedata_per_day,
        ),
        settings.twelvedata_base_url,
        timeout_s=settings.twelvedata_timeout_s,
        price_ttl_s=settings.twelvedata_price_ttl_s,
    )
    cache = CandleCache(settings.cache_dir / "candles.db")
    return MarketDataService([binance, twelvedata], cache, price_ttl_s=settings.price_ttl_s)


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


def _when(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%a %d %b %H:%M UTC")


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


class Usage(BaseModel):
    day: str
    used_today: int
    daily_limit: int
    per_minute_limit: int
    used_last_minute: int
    exhausted: bool
    resets_at: str
    note: str = "Counts only requests made by SignalIQ."

    @classmethod
    def of(cls, u: BudgetUsage) -> "Usage":
        return cls(
            day=u.day,
            used_today=u.used_today,
            daily_limit=u.daily_limit,
            per_minute_limit=u.per_minute_limit,
            used_last_minute=u.used_last_minute,
            exhausted=u.exhausted,
            resets_at=iso(u.resets_at_ms) or "",
        )


class ProviderStatus(BaseModel):
    name: str
    configured: bool
    message: str | None = None
    base_url: str | None = None
    last_success_at: str | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None
    last_error_at: str | None = None
    usage: Usage | None = None


class MarketSession(BaseModel):
    """Whether the market is trading now, from the session calendar (not the provider).

    Holidays and early closes are not modelled; the note says so when relevant."""

    open: bool
    calendar: str
    closed_since: str | None = None
    reopens_at: str | None = None
    next_close: str | None = None
    note: str | None = None

    @classmethod
    def of(cls, calendar: str, s: MarketState) -> "MarketSession":
        note = None
        if not s.open and s.reopens_at_ms is not None and s.closed_since_ms is not None:
            note = (
                f"Market closed for the weekend since {_when(s.closed_since_ms)}; reopens "
                f"{_when(s.reopens_at_ms)}. Prices and candles are from before the close."
            )
        return cls(
            open=s.open,
            calendar=calendar,
            closed_since=iso(s.closed_since_ms),
            reopens_at=iso(s.reopens_at_ms),
            next_close=iso(s.next_close_ms),
            note=note,
        )


class MarketInfo(BaseModel):
    symbol: str
    display_name: str
    # "connected" | "not_configured" (provider needs a key) | "not_connected"
    status: str
    message: str | None = None
    provider: str | None = None
    provider_symbol: str | None = None
    source: Source | None = None
    timeframes: list[Timeframe] = []
    market: MarketSession | None = None
    last_candle_timeframe: Timeframe = Timeframe.H1
    last_candle_at: str | None = None
    price_ttl_seconds: float | None = None
    price_decimals: int
    contract_size: float
    contract_size_source: str


class MarketsResponse(BaseModel):
    providers: list[ProviderStatus]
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
    market: MarketSession


class CandleOut(BaseModel):
    open_time: int
    open: float
    high: float
    low: float
    close: float
    volume: float | None  # null when the provider does not report volume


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
    market: MarketSession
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
    market: MarketSession
    timeframes: list[TimeframeCoverageOut]


def _session(service: MarketDataService, symbol: str) -> MarketSession:
    return MarketSession.of(service.calendar(symbol).name, service.market_state(symbol))


# -- routes ----------------------------------------------------------------------------


@router.get("", response_model=MarketsResponse)
def list_markets(service: ServiceDep) -> MarketsResponse:
    providers = []
    for p in service.providers:
        h = service.healths[p.name]
        usage = p.usage()
        providers.append(
            ProviderStatus(
                name=p.name,
                configured=p.configured,
                message=p.not_configured_message(),
                base_url=getattr(p, "base_url", None),
                last_success_at=iso(h.last_success_ms),
                last_error_code=h.last_error_code,
                last_error_message=h.last_error_message,
                last_error_at=iso(h.last_error_ms),
                usage=Usage.of(usage) if isinstance(usage, BudgetUsage) else None,
            )
        )

    instruments = []
    for inst in INSTRUMENTS:
        common = {
            "symbol": inst.symbol,
            "display_name": inst.display_name,
            "price_decimals": inst.price_decimals,
            "contract_size": float(inst.contract_size),
            "contract_size_source": inst.contract_size_source,
        }
        provider = service.route(inst.symbol)
        if provider is None:
            instruments.append(
                MarketInfo(
                    **common,
                    status="not_connected",
                    provider=inst.provider or None,
                    message=service.not_connected_reason(inst.symbol),
                )
            )
            continue
        _, _, last = service.cache.summary(inst.symbol, Timeframe.H1)
        instruments.append(
            MarketInfo(
                **common,
                status="connected" if provider.configured else "not_configured",
                message=provider.not_configured_message(),
                provider=provider.name,
                provider_symbol=provider.provider_symbol(inst.symbol),
                source=Source.of(provider.source(inst.symbol)),
                timeframes=list(Timeframe),
                market=_session(service, inst.symbol),
                last_candle_at=iso(last),
                price_ttl_seconds=(
                    provider.price_ttl_s
                    if provider.price_ttl_s is not None
                    else service.price_ttl_ms / 1000
                ),
            )
        )
    return MarketsResponse(providers=providers, instruments=instruments)


@router.get("/{symbol}/price", response_model=PriceResponse)
def latest_price(symbol: str, service: ServiceDep) -> PriceResponse:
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
        market=_session(service, q.symbol),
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
        market=_session(service, result.symbol),
        candles=[
            CandleOut(
                open_time=int(r.open_time),
                open=r.open,
                high=r.high,
                low=r.low,
                close=r.close,
                volume=None if math.isnan(r.volume) else r.volume,
            )
            for r in df.itertuples(index=False)
        ],
    )


@router.get("/{symbol}/coverage", response_model=CoverageResponse)
def coverage(symbol: str, service: ServiceDep) -> CoverageResponse:
    """Closed candles already cached locally, per timeframe. No network calls."""
    rows = service.coverage(symbol)
    canonical = service.resolve_symbol(symbol)
    provider = service.provider_for(canonical)
    return CoverageResponse(
        symbol=canonical,
        provider_symbol=provider.provider_symbol(canonical),
        source=Source.of(provider.source(canonical)),
        market=_session(service, canonical),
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
