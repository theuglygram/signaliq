"""Every tunable threshold for Step 4 setup checks, in one place.

These are descriptive thresholds, NOT a scoring model. Changing them changes which
check says good/caution/bad; it never produces a probability. Every report includes
the config it used (reproducibility).
"""

from dataclasses import asdict, dataclass

from app.market.timeframes import Timeframe


@dataclass(frozen=True)
class AnalysisConfig:
    # -- data ---------------------------------------------------------------------
    # Closed candles fetched per timeframe. >= 5x the slowest EMA so EMA200 has
    # warmed up (an EMA still depends noticeably on its seed for ~3x its period).
    candles_per_timeframe: int = 1000
    trend_timeframes: tuple[Timeframe, ...] = (
        Timeframe.M15,
        Timeframe.H1,
        Timeframe.H4,
        Timeframe.D1,
    )
    # ATR from this timeframe is the yardstick for all "in ATR" distances.
    reference_timeframe: Timeframe = Timeframe.H1

    # -- indicator periods ------------------------------------------------------------
    ema_fast: int = 20
    ema_mid: int = 50
    ema_slow: int = 200
    rsi_period: int = 14
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    atr_period: int = 14
    bb_period: int = 20
    bb_std: float = 2.0
    volume_avg_period: int = 20

    # -- structure ---------------------------------------------------------------------
    # A swing high/low needs this many candles on each side; it is only confirmed
    # once that many later candles have closed (no look-ahead).
    pivot_window: int = 3
    # Pivots from the most recent N candles feed support/resistance levels.
    level_lookback_candles: int = 300
    # Pivots within this many reference ATRs are merged into one level.
    level_tolerance_atr: float = 0.5
    # How many levels above and below the price to report.
    levels_each_side: int = 3

    # -- trend ---------------------------------------------------------------------------
    # EMA-mid slope is measured over this many candles...
    slope_lookback: int = 10
    # ...and counts as flat if it moved less than this many ATRs of that timeframe.
    slope_flat_atr: float = 0.5

    # -- order and entry checks ---------------------------------------------------------
    # A pending order further than this from the live price is flagged as "far".
    pending_far_atr: float = 3.0
    # A MARKET order's stated entry further than this from the live price is flagged.
    market_stated_far_atr: float = 0.5

    # -- stop-loss checks ---------------------------------------------------------------
    sl_tight_atr: float = 1.0  # tighter than this is inside normal H1 noise
    sl_wide_atr: float = 4.0  # wider than this is unusually wide
    # SL "just beyond" a swing/level if the buffer is smaller than this.
    sl_min_buffer_atr: float = 0.2

    # -- obstacles ----------------------------------------------------------------------
    # Without a TP, levels within this distance in the trade's direction are obstacles.
    obstacle_atr: float = 1.5

    # -- momentum / volatility (descriptive only) --------------------------------------
    rsi_overbought: float = 70.0
    rsi_oversold: float = 30.0
    volume_high_ratio: float = 1.5
    volume_low_ratio: float = 0.5

    def as_dict(self) -> dict:
        d = asdict(self)
        d["trend_timeframes"] = [tf.value for tf in self.trend_timeframes]
        d["reference_timeframe"] = self.reference_timeframe.value
        return d


DEFAULT_CONFIG = AnalysisConfig()
