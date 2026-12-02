"""Glue between a resolved signal (Step 2/4) and the Step 5 engine.

Never raises for data problems: a provider error (e.g. the Twelve Data daily budget is
used up) or an unusable signal becomes `available: false` with a plain reason, so the
Step 4 checks are still returned.
"""

import time
from decimal import Decimal

from app.analysis.config import AnalysisConfig
from app.analysis.models import CheckOut
from app.analysis.structure import Level
from app.instruments import INSTRUMENTS
from app.market.errors import ProviderError
from app.market.router import iso
from app.market.service import MarketDataService
from app.market.timeframes import Timeframe
from app.odds.config import STOP_FILL_NOTES, OddsConfig
from app.odds.engine import (
    OddsUnavailable,
    SignalSpec,
    build_context,
    compute_odds,
    validation_ref,
)
from app.odds.models import (
    NOTE_SPREAD_INCLUDED,
    NOTE_SPREAD_NOT_INCLUDED,
    CandlesUsed,
    OddsParams,
    OddsReport,
    SuggestionsReport,
)
from app.odds.service import replay_candles, validation_for
from app.odds.suggestions import build_suggestions
from app.signals.models import ParsedSignal


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


def compute_signal_odds(
    market: MarketDataService,
    symbol: str,
    signal: ParsedSignal,
    live: float,
    levels: list[Level],
    checks: list[CheckOut],
    timeframe: Timeframe,
    horizon_bars: int | None,
    acfg: AnalysisConfig,
    ocfg: OddsConfig,
    analyzed_at_ms: int,
) -> tuple[OddsReport, SuggestionsReport]:
    timings: dict[str, float] = {}
    if timeframe not in ocfg.timeframes:
        reason = f"Odds can be replayed on {', '.join(t.value for t in ocfg.timeframes)} only."
        return OddsReport(available=False, reason=reason), SuggestionsReport(available=False, reason=reason)
    horizon = horizon_bars or ocfg.horizon(timeframe)
    inst = next(i for i in INSTRUMENTS if i.symbol == symbol)
    spread = float(inst.spread_points)
    spread_note = NOTE_SPREAD_INCLUDED if spread > 0 else NOTE_SPREAD_NOT_INCLUDED

    def unavailable(reason: str, code: str | None = None) -> tuple[OddsReport, SuggestionsReport]:
        return (
            OddsReport(available=False, reason=reason, error_code=code, spread_note=spread_note,
                       timings_ms=timings),
            SuggestionsReport(available=False, reason=reason),
        )

    t0 = time.perf_counter()
    try:
        candles = replay_candles(market, symbol, timeframe, ocfg)
    except ProviderError as exc:
        return unavailable(
            f"Could not load the {timeframe.value} history needed for the odds: {exc.message}",
            exc.code,
        )
    timings["candles"] = _ms(t0)
    df = candles.frame
    if signal.entry is None or signal.stop_loss is None or signal.direction is None:
        return unavailable("The signal has no usable entry and stop-loss.")

    order_type = signal.order_type if signal.order_type and signal.order_type != "MARKET" else "MARKET"
    spec = SignalSpec(
        direction=1 if signal.direction == "BUY" else -1,
        order_type=order_type,  # type: ignore[arg-type]
        entry=float(signal.entry),
        stop_loss=float(signal.stop_loss),
        take_profits=tuple(float(tp.price) for tp in signal.take_profits),
        live_price=live,
        lot=Decimal(str(signal.lot_size)) if signal.lot_size is not None else None,
        contract_size=inst.contract_size,
        spread=spread,
        decimals=inst.price_decimals,
    )
    try:
        t0 = time.perf_counter()
        ctx = build_context(df, timeframe.value, horizon, acfg, ocfg, levels)
        timings["prepare"] = _ms(t0)
        t0 = time.perf_counter()
        validation = validation_for(market, symbol, timeframe, horizon, df, acfg, ocfg)
        timings["validation"] = _ms(t0)
        t0 = time.perf_counter()
        odds = compute_odds(ctx, spec, checks, validation)
        timings["odds"] = _ms(t0)
        t0 = time.perf_counter()
        suggestions = build_suggestions(ctx, spec, odds)
        timings["suggestions"] = _ms(t0)
    except OddsUnavailable as exc:
        return unavailable(str(exc))

    first = int(df["open_time"].iloc[0]) if len(df) else None
    last = int(df["open_time"].iloc[-1]) if len(df) else None
    side_atr = None
    if spec.order_type != "MARKET":
        side_atr = round(abs(spec.entry - live) / ctx.atr_now, 3)
    report = OddsReport(
        available=True,
        spread_note=spread_note,
        policy_note=STOP_FILL_NOTES[ocfg.stop_fill_bar_policy],
        params=OddsParams(
            timeframe=timeframe.value,
            horizon_bars=horizon,
            trigger_window_bars=ctx.trigger_window if spec.order_type != "MARKET" else None,
            atr_now=round(ctx.atr_now, inst.price_decimals + 2),
            entry=spec.entry,
            stop_loss=spec.stop_loss,
            sl_distance=round(spec.sl_distance, inst.price_decimals + 2),
            sl_atr=round(spec.sl_distance / ctx.atr_now, 3),
            entry_distance_atr=side_atr,
            spread_points=spread,
            spread_included=spread > 0,
            stop_fill_bar_policy=ocfg.stop_fill_bar_policy,
            risk_usd=None if spec.risk_usd is None else round(spec.risk_usd, 2),
            analyzed_at=iso(analyzed_at_ms) or "",
            candles=CandlesUsed(
                timeframe=timeframe.value,
                count=len(df),
                first_open_time=first,
                last_open_time=last,
                first_open_at=iso(first),
                last_open_at=iso(last),
            ),
            config=ocfg.as_dict(),
        ),
        reference_target=odds.reference,
        baseline=odds.baseline,
        conditional=odds.conditional,
        pending=odds.pending,
        exit_levels=odds.exit_levels,
        verdict=odds.verdict,
        validation=validation_ref(validation, symbol, timeframe.value),
        timings_ms=timings,
    )
    return report, suggestions
