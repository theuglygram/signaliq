"""Every tunable default for the Step 5 odds engine, in one place.

What the engine produces is a HISTORICAL HIT RATE OF SIMILAR SETUPS on the same
instrument, never a prediction. Changing these values changes which history is
replayed and how results are labelled; every report includes the config it used.
"""

from dataclasses import asdict, dataclass, field

from app.market.timeframes import Timeframe

STOP_FILL_POLICIES = ("close_beyond_sl", "conservative")
STOP_FILL_NOTES = {
    "close_beyond_sl": (
        "Stop orders: on the fill bar the stop-loss counts only if the bar closes beyond "
        "it (policy close_beyond_sl)."
    ),
    "conservative": (
        "Stop orders: on the fill bar the stop-loss counts if the bar's range reaches it "
        "(policy conservative)."
    ),
}


def _tf_map(m15: int, h1: int, h4: int) -> dict[str, int]:
    return {"M15": m15, "H1": h1, "H4": h4}


@dataclass(frozen=True)
class OddsConfig:
    # -- data -------------------------------------------------------------------------
    # Timeframes the user may replay on, and the default.
    timeframes: tuple[Timeframe, ...] = (Timeframe.M15, Timeframe.H1, Timeframe.H4)
    default_timeframe: Timeframe = Timeframe.H1
    # Closed candles replayed (fetched once, then served from the cache).
    history_candles: int = 10_000
    # ATR period used to normalise distances (ATR14, Wilder, as in Step 4).
    atr_period: int = 14

    # -- trade simulation ----------------------------------------------------------------
    # Horizon: the most bars a simulated trade may stay open before it is closed at that
    # bar's close ("TIMEOUT"). Defaults cover about 24 h (M15), 2 days (H1), 5 days (H4).
    horizon_bars: dict[str, int] = field(default_factory=lambda: _tf_map(96, 48, 30))
    # Pending orders get this many bars to trigger (about 24 h on each timeframe).
    trigger_window_bars: dict[str, int] = field(default_factory=lambda: _tf_map(96, 24, 6))
    # Largest horizon a request may ask for.
    max_horizon_bars: int = 500
    # STOP orders (BUY STOP / SELL STOP): does the stop-loss count on the bar that fills
    # the order?
    #   "close_beyond_sl" (default): only if that bar CLOSES beyond the SL. The price was
    #       moving toward the order, so the bar's far extreme normally came before the fill.
    #   "conservative": if the bar's range reaches the SL at all (the earlier rule; it
    #       counts some stop-outs that probably happened before the order existed).
    # LIMIT orders always use the conservative rule.
    stop_fill_bar_policy: str = "close_beyond_sl"

    # -- statistics ----------------------------------------------------------------------
    # z for 95% intervals (Wilson for rates, normal approximation for mean R).
    z: float = 1.96
    # Conditional (trend-matched) statistics need at least this many matching trials;
    # with fewer, only the baseline is shown ("too few similar cases").
    min_conditional_trials: int = 100
    # Any statistic with fewer trials than this is reported as "too few cases".
    min_trials: int = 30

    # -- exit-level table ------------------------------------------------------------------
    exit_r_multiples: tuple[float, ...] = (1.0, 1.5, 2.0, 3.0)
    exit_atr_multiples: tuple[float, ...] = (1.0, 2.0, 3.0)
    # Nearest support/resistance levels in the profit direction added to the table.
    exit_sr_levels: int = 2
    # With no TP given, the verdict is judged at this R multiple (a neutral reference,
    # NOT the best level in the table: picking the best of many would overstate it).
    verdict_reference_r: float = 2.0

    # -- suggestions -------------------------------------------------------------------------
    # SL alternative "beyond the swing": this far beyond the nearest confirmed swing.
    sl_swing_buffer_atr: float = 0.25
    # Fixed SL alternatives, in ATR.
    sl_fixed_atr: tuple[float, ...] = (1.0, 1.5, 2.0)
    # Pullback entries further than this from the price are not suggested.
    max_pullback_atr: float = 3.0
    # Hold-out: rank alternatives on the first share of history, report on the rest.
    holdout_split: float = 0.7
    # "Poor EV": a setup whose mean result is at or below this (in R) is not worth taking
    # when its hit rate is also not clearly above break-even.
    poor_ev_r: float = 0.0

    # -- validation ------------------------------------------------------------------------------
    validation_train_share: float = 0.7
    # Rolling variant: estimates use only trials that ended within this many bars before
    # the test setup.
    validation_rolling_bars: int = 3000
    # Grid of test setups (both directions): SL in ATR and reward:risk ratios.
    validation_sl_atr: tuple[float, ...] = (0.75, 1.0, 1.5, 2.0, 3.0)
    validation_rr: tuple[float, ...] = (1.0, 1.5, 2.0, 3.0)
    # Test setups sampled from the test period (fixed seed: reproducible).
    validation_samples: int = 4000
    validation_seed: int = 7
    validation_buckets: int = 10
    # Estimates need at least this many earlier trials; earlier setups are skipped.
    validation_min_trials: int = 200
    # Fewer candles than this: "not validated" (the 30% test period would be too short).
    validation_min_candles: int = 2000

    def __post_init__(self) -> None:
        if self.stop_fill_bar_policy not in STOP_FILL_POLICIES:
            raise ValueError(
                f"stop_fill_bar_policy must be one of {STOP_FILL_POLICIES}, "
                f"got {self.stop_fill_bar_policy!r}"
            )

    def horizon(self, timeframe: Timeframe) -> int:
        return self.horizon_bars[timeframe.value]

    def trigger_window(self, timeframe: Timeframe) -> int:
        return self.trigger_window_bars[timeframe.value]

    def as_dict(self) -> dict:
        d = asdict(self)
        d["timeframes"] = [t.value for t in self.timeframes]
        d["default_timeframe"] = self.default_timeframe.value
        return d


DEFAULT_ODDS_CONFIG = OddsConfig()
