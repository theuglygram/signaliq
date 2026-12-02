from typing import Any, Literal

from pydantic import BaseModel

from app.market.router import Source
from app.odds.models import OddsReport, SuggestionsReport
from app.signals.models import ParsedSignal

DISCLAIMER = (
    "The checks are facts about the setup. The odds are historical hit rates of similar "
    "setups, not a prediction."
)

CheckStatus = Literal["good", "caution", "bad", "info"]


class CheckOut(BaseModel):
    id: str
    title: str
    status: CheckStatus
    message: str
    data: dict[str, Any] = {}


class PriceInfo(BaseModel):
    symbol: str
    provider_symbol: str
    value: float
    fetched_at: str
    cached: bool
    source: Source


class IndicatorValues(BaseModel):
    """Values on the last CLOSED candle of the timeframe. null = not enough data."""

    close: float | None
    ema_fast: float | None
    ema_mid: float | None
    ema_slow: float | None
    rsi: float | None
    macd: float | None
    macd_signal: float | None
    macd_hist: float | None
    atr: float | None
    bb_upper: float | None
    bb_middle: float | None
    bb_lower: float | None
    bb_percent_b: float | None
    volume_ratio: float | None


class CandleRange(BaseModel):
    count: int
    first_open_time: int | None
    last_open_time: int | None
    first_open_at: str | None
    last_open_at: str | None
    missing_candles: int


class TimeframeAnalysis(BaseModel):
    timeframe: str
    trend: Literal["up", "down", "sideways", "insufficient_data"]
    reasons: list[str]
    structure: str
    indicators: IndicatorValues
    candles: CandleRange


class LevelOut(BaseModel):
    price: float
    touches: int
    distance: float
    distance_atr: float | None
    last_touch_at: str | None
    timeframes: list[str]


class LevelsOut(BaseModel):
    reference_timeframe: str
    reference_atr: float | None
    tolerance: float | None
    above: list[LevelOut]
    below: list[LevelOut]


class Reproducibility(BaseModel):
    analyzed_at: str
    analyzed_at_ms: int
    provider: str
    price_fetched_at: str | None
    candles: dict[str, CandleRange]
    config: dict[str, Any]


class AnalysisReport(BaseModel):
    analyzed: bool
    reason: str | None = None
    disclaimer: str = DISCLAIMER
    parsed: ParsedSignal
    price: PriceInfo | None = None
    timeframes: list[TimeframeAnalysis] = []
    levels: LevelsOut | None = None
    checks: list[CheckOut] = []
    odds: OddsReport | None = None
    suggestions: SuggestionsReport | None = None
    reproducibility: Reproducibility | None = None
