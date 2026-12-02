"""Step 4 orchestration: parse -> live price -> closed candles -> indicators,
structure and trend per timeframe -> setup checks. Stores nothing.
"""

import math
import time
from collections.abc import Callable

import pandas as pd

from app.analysis.config import DEFAULT_CONFIG, AnalysisConfig
from app.analysis.indicators import compute_all
from app.analysis.models import (
    AnalysisReport,
    CandleRange,
    IndicatorValues,
    LevelOut,
    LevelsOut,
    PriceInfo,
    Reproducibility,
    TimeframeAnalysis,
)
from app.analysis.setup import SetupContext, num, run_checks
from app.analysis.structure import (
    Pivot,
    classify_trend,
    cluster_levels,
    find_pivots,
    nearest_levels,
)
from app.instruments import INSTRUMENTS
from app.market.errors import MarketNotConnectedError
from app.market.router import Source, iso
from app.market.service import CandleResult, MarketDataService
from app.market.timeframes import Timeframe
from app.odds.config import DEFAULT_ODDS_CONFIG, OddsConfig
from app.odds.signal import compute_signal_odds
from app.signals.models import ParsedSignal
from app.signals.parser import parse_signal, resolve_market_entry

_LEVEL_TIMEFRAMES = (Timeframe.H1, Timeframe.H4)


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _not_analyzed(parsed: ParsedSignal) -> str | None:
    """Why analysis can't run on this parse result, or None if it can."""
    if parsed.errors:
        return "The signal has errors. Fix them (see 'What I understood') before analysis."
    if parsed.instrument is None or parsed.direction is None or parsed.stop_loss is None:
        return "The signal is missing required fields."
    if parsed.entry is None and parsed.entry_source != "market_pending":
        if parsed.entry_range:
            return "The entry is a range. Confirm a single entry price before analysis."
        return "No entry price."
    return None


def _candle_range(result: CandleResult) -> CandleRange:
    df = result.frame
    first = int(df["open_time"].iloc[0]) if len(df) else None
    last = int(df["open_time"].iloc[-1]) if len(df) else None
    return CandleRange(
        count=len(df),
        first_open_time=first,
        last_open_time=last,
        first_open_at=iso(first),
        last_open_at=iso(last),
        missing_candles=result.missing_candles,
    )


def _indicator_values(df: pd.DataFrame, ind: pd.DataFrame) -> IndicatorValues:
    if df.empty:
        return IndicatorValues(**{k: None for k in IndicatorValues.model_fields})
    last = ind.iloc[-1]
    return IndicatorValues(close=num(df["close"].iloc[-1]), **{c: num(last[c]) for c in ind.columns})


def analyze_text(
    text: str,
    market: MarketDataService,
    cfg: AnalysisConfig = DEFAULT_CONFIG,
    clock_ms: Callable[[], int] = _now_ms,
    *,
    timeframe: Timeframe | None = None,
    horizon_bars: int | None = None,
    ocfg: OddsConfig = DEFAULT_ODDS_CONFIG,
    with_odds: bool = True,
) -> AnalysisReport:
    parsed = parse_signal(text)
    reason = _not_analyzed(parsed)
    if reason:
        return AnalysisReport(analyzed=False, reason=reason, parsed=parsed)

    symbol = parsed.instrument.symbol
    try:
        market.resolve_symbol(symbol)
    except MarketNotConnectedError:
        connected = ", ".join(
            i.symbol for i in INSTRUMENTS if market.route(i.symbol) is not None
        )
        raise MarketNotConnectedError(
            f"Market data for {symbol} is not connected yet. "
            f"{market.not_connected_reason(symbol)} Connected: {connected}. "
            "This signal can't be analysed.",
            details={"symbol": symbol, "parsed": parsed.model_dump(mode="json")},
        ) from None

    analyzed_at = clock_ms()
    price_result = market.latest_price(symbol)
    quote = price_result.quote
    live = float(quote.price)
    signal = (
        resolve_market_entry(parsed, quote.price)
        if parsed.entry_source == "market_pending"
        else parsed
    )
    decimals = parsed.instrument.price_decimals

    timeframes: list[TimeframeAnalysis] = []
    trends = {}
    frames: dict[Timeframe, tuple[pd.DataFrame, pd.DataFrame, list[Pivot]]] = {}
    ranges: dict[str, CandleRange] = {}
    for tf in cfg.trend_timeframes:
        result = market.candles(symbol, tf, cfg.candles_per_timeframe)
        df = result.frame.reset_index(drop=True)
        ind = compute_all(df, cfg)
        pivots = find_pivots(df, cfg.pivot_window)
        trend = classify_trend(df, ind, pivots, cfg, decimals)
        trends[tf] = trend
        frames[tf] = (df, ind, pivots)
        ranges[tf.value] = _candle_range(result)
        timeframes.append(
            TimeframeAnalysis(
                timeframe=tf.value,
                trend=trend.direction,
                reasons=trend.reasons,
                structure=trend.structure,
                indicators=_indicator_values(df, ind),
                candles=ranges[tf.value],
            )
        )

    ref_tf = cfg.reference_timeframe
    ref_df, ref_ind, ref_pivots = frames[ref_tf]
    ref_atr = float(ref_ind["atr"].iloc[-1]) if len(ref_ind) else math.nan
    ref_last = ref_ind.iloc[-1].copy() if len(ref_ind) else pd.Series(dtype="float64")
    if len(ref_ind) >= 2:
        ref_last["macd_hist_prev"] = ref_ind["macd_hist"].iloc[-2]

    # Support/resistance from recent confirmed pivots on H1 and H4.
    level_pivots: list[tuple[Pivot, str]] = []
    for tf in _LEVEL_TIMEFRAMES:
        if tf not in frames:
            continue
        df_tf, _, piv = frames[tf]
        start = max(0, len(df_tf) - cfg.level_lookback_candles)
        level_pivots += [(p, tf.value) for p in piv if p.index >= start]
    has_atr = not math.isnan(ref_atr) and ref_atr > 0
    tolerance = cfg.level_tolerance_atr * ref_atr if has_atr else math.nan
    levels = cluster_levels(level_pivots, tolerance) if has_atr else []
    above, below = nearest_levels(levels, live, cfg.levels_each_side)

    ref_start = max(0, len(ref_df) - cfg.level_lookback_candles)
    checks = run_checks(
        SetupContext(
            signal=signal,
            live_price=live,
            reference_atr=ref_atr,
            reference_indicators=ref_last,
            trends=trends,
            reference_pivots=[p for p in ref_pivots if p.index >= ref_start],
            levels=levels,
            decimals=decimals,
            cfg=cfg,
        )
    )

    odds = suggestions = None
    if with_odds:
        odds, suggestions = compute_signal_odds(
            market, symbol, signal, live, levels, checks,
            timeframe or ocfg.default_timeframe, horizon_bars, cfg, ocfg, analyzed_at,
        )

    def level_out(lv) -> LevelOut:
        d = abs(lv.price - live)
        return LevelOut(
            price=round(lv.price, decimals + 2),
            touches=lv.touches,
            distance=round(d, decimals + 2),
            distance_atr=num(d / ref_atr) if has_atr else None,
            last_touch_at=iso(lv.last_touch_time),
            timeframes=sorted(lv.timeframes),
        )

    return AnalysisReport(
        analyzed=True,
        parsed=signal,
        price=PriceInfo(
            symbol=quote.symbol,
            provider_symbol=quote.provider_symbol,
            value=live,
            fetched_at=iso(quote.fetched_at_ms) or "",
            cached=price_result.cached,
            source=Source.of(quote.source),
        ),
        timeframes=timeframes,
        levels=LevelsOut(
            reference_timeframe=ref_tf.value,
            reference_atr=num(ref_atr),
            tolerance=num(tolerance),
            above=[level_out(lv) for lv in above],
            below=[level_out(lv) for lv in below],
        ),
        checks=checks,
        odds=odds,
        suggestions=suggestions,
        reproducibility=Reproducibility(
            analyzed_at=iso(analyzed_at) or "",
            analyzed_at_ms=analyzed_at,
            provider=market.provider_for(symbol).name,
            price_fetched_at=iso(quote.fetched_at_ms),
            candles=ranges,
            config=cfg.as_dict(),
        ),
    )
