"""Historical replay: how often did a trade like this one reach its target first?

Pure functions on a closed-candle DataFrame (no I/O). Vectorised with numpy.

METHOD (one "trial" per historical bar i):
- Distances are normalised by ATR14 of the chosen timeframe: the signal's SL and target
  distances are expressed in ATRs of the latest bar, and each trial uses the same ATR
  multiples of ITS OWN ATR at bar i (so quiet and volatile periods are comparable).
- Market order: enter at close[i] in the signal's direction, then walk bars
  i+1 .. i+horizon. The first bar whose range reaches the SL or the target decides.
- Same bar touches both: candles do not tell which came first, so the SL is counted
  first (conservative) and the trial is flagged "ambiguous".
- Neither within the horizon: TIMEOUT, closed at the close of bar i+horizon, and the
  realised R (positive or negative) is recorded.
- Pending order: a virtual order at the same ATR distance from close[i] on the correct
  side (BUY STOP / SELL LIMIT above, BUY LIMIT / SELL STOP below) may trigger within the
  next `trigger_window` bars. Fill at the order price, or at the open if the market
  gaps through it. On the trigger bar itself the target never counts (we cannot know
  whether it was touched before the fill). The stop counts on that bar for LIMIT orders
  if the bar's range reaches it (the dip that fills a limit can run on into the stop),
  but for STOP orders only if the bar CLOSES beyond it (the bar's far extreme came
  before the price moved into the order) - policy "close_beyond_sl", the default; policy
  "conservative" applies the range rule to stop orders too. Both cases are flagged "ambiguous". The trade
  then runs `horizon` more bars.
- Spread (if set): bought at the ask, sold at the bid. With mid-price candles this means
  the target needs `spread` more favourable movement, the stop needs `spread` less
  adverse movement, and timeouts pay the spread. It is given in ATRs (today's spread /
  today's ATR) and scaled by each trial's own ATR, like every other distance.
- NO LOOK-AHEAD: a trial at bar i reads only bars i .. i+trigger_window+horizon. Every
  trial records `end_index` (the last bar it may read) so validation can use only
  trials that ended before a test setup. ATR and the trend state at bar i use only bars
  <= i (both are causal; tested).
"""

from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd

from app.analysis.config import AnalysisConfig
from app.analysis.indicators import atr as atr_series
from app.analysis.indicators import ema
from app.analysis.structure import find_pivots

OrderType = Literal["MARKET", "BUY_STOP", "SELL_STOP", "BUY_LIMIT", "SELL_LIMIT"]
TP, SL, TIMEOUT = 1, -1, 0
# Trend state codes (relative to nothing; compare with the trade direction separately).
UP, DOWN, SIDEWAYS, NO_TREND = 1, -1, 0, -9


@dataclass(frozen=True)
class Bars:
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    atr: np.ndarray
    open_time: np.ndarray

    @classmethod
    def from_frame(cls, df: pd.DataFrame, atr_period: int = 14) -> "Bars":
        df = df.reset_index(drop=True)
        return cls(
            open=df["open"].to_numpy(dtype="float64"),
            high=df["high"].to_numpy(dtype="float64"),
            low=df["low"].to_numpy(dtype="float64"),
            close=df["close"].to_numpy(dtype="float64"),
            atr=atr_series(df, atr_period).to_numpy(dtype="float64"),
            open_time=df["open_time"].to_numpy(dtype="int64"),
        )

    def __len__(self) -> int:
        return len(self.close)


@dataclass(frozen=True)
class Outcomes:
    """Per-trial results for one (SL, target) pair. Arrays are aligned by trial."""

    index: np.ndarray  # signal bar i
    end_index: np.ndarray  # last bar the trial may read (i + trigger_window + horizon)
    triggered: np.ndarray  # bool (always True for market orders)
    wait: np.ndarray  # bars until the fill (0 for market orders)
    outcome: np.ndarray  # TP / SL / TIMEOUT (only meaningful where triggered)
    r: np.ndarray  # realised R; 0 where not triggered
    bars: np.ndarray  # bars from fill to resolution (>= 1)
    ambiguous: np.ndarray  # bool: SL and target (or fill) on the same bar
    mfe_r: np.ndarray  # max favourable excursion before resolution, in R
    mae_r: np.ndarray  # max adverse excursion before resolution, in R
    reward_risk: float  # target distance / SL distance

    def __len__(self) -> int:
        return len(self.index)

    def subset(self, mask: np.ndarray) -> "Outcomes":
        return Outcomes(
            **{
                k: (getattr(self, k)[mask] if k != "reward_risk" else self.reward_risk)
                for k in self.__dataclass_fields__
            }
        )


def order_side(order_type: OrderType) -> int:
    """+1 if the pending order sits above the price, -1 below, 0 for market."""
    return {"MARKET": 0, "BUY_STOP": 1, "SELL_LIMIT": 1, "BUY_LIMIT": -1, "SELL_STOP": -1}[
        order_type
    ]


def eligible_indices(bars: Bars, lookahead: int) -> np.ndarray:
    """Bars with a valid ATR and at least `lookahead` later bars."""
    n = len(bars)
    idx = np.arange(max(0, n - lookahead))
    a = bars.atr[idx]
    return idx[np.isfinite(a) & (a > 0)]


def _first_true(mask: np.ndarray) -> np.ndarray:
    """Column of the first True per row, or mask.shape[1] if none."""
    hit = mask.any(axis=1)
    return np.where(hit, mask.argmax(axis=1), mask.shape[1])


def simulate(
    bars: Bars,
    direction: int,
    sl_atr: float,
    target_atrs: list[float] | tuple[float, ...],
    horizon: int,
    *,
    order_type: OrderType = "MARKET",
    entry_atr: float = 0.0,
    trigger_window: int = 0,
    spread_atr: float = 0.0,
    stop_fill_policy: str = "close_beyond_sl",
) -> list[Outcomes]:
    """Replay every eligible bar; one Outcomes per target (all share the same SL)."""
    if stop_fill_policy not in ("close_beyond_sl", "conservative"):
        raise ValueError(f"unknown stop_fill_policy {stop_fill_policy!r}")
    if direction not in (1, -1):
        raise ValueError("direction must be +1 (buy) or -1 (sell)")
    if sl_atr <= 0 or horizon < 1:
        raise ValueError("sl_atr must be > 0 and horizon >= 1")
    side = order_side(order_type)
    window = trigger_window if side else 0
    idx = eligible_indices(bars, window + horizon)
    a = bars.atr[idx]
    dsl = sl_atr * a
    if spread_atr >= sl_atr:
        raise ValueError("spread is larger than the stop distance")
    spread = spread_atr * a

    if side == 0:
        start = idx + 1  # first bar after the entry close
        span = horizon
        fill = bars.close[idx]
        triggered = np.ones(len(idx), dtype=bool)
        wait = np.zeros(len(idx), dtype=np.int64)
    else:
        level = bars.close[idx] + side * entry_atr * a
        tw = idx[:, None] + 1 + np.arange(window)
        touched = bars.high[tw] >= level[:, None] if side > 0 else bars.low[tw] <= level[:, None]
        first = _first_true(touched)
        triggered = first < window
        t = idx + 1 + np.minimum(first, window - 1)
        opens = bars.open[t]
        # Gapping through the order fills at the open (worse for stops, better for limits).
        fill = np.maximum(opens, level) if side > 0 else np.minimum(opens, level)
        start = t  # the trigger bar is part of the trade (only the SL may count on it)
        span = horizon + 1
        wait = np.where(triggered, first + 1, window)

    cols = start[:, None] + np.arange(span)
    hi, lo, cl = bars.high[cols], bars.low[cols], bars.close[cols]
    f = fill[:, None]
    if direction > 0:
        fav, adv = hi - f, f - lo
    else:
        fav, adv = f - lo, hi - f
    if side != 0:
        fav = fav.copy()
        fav[:, 0] = -np.inf  # target not counted on the trigger bar (conservative)
        if side == direction and stop_fill_policy == "close_beyond_sl":
            # STOP order: price was moving toward the order, so the trigger bar's adverse
            # extreme normally came BEFORE the fill. Only the close is known to be after
            # it, so the stop counts on that bar only if the close is beyond it.
            adv = adv.copy()
            adv[:, 0] = direction * (fill - cl[:, 0])
        # LIMIT orders (and STOP orders under the "conservative" policy): the bar's full
        # adverse extreme counts, since the move that fills a limit can run into the stop.

    sl_hit = adv >= (dsl - spread)[:, None]
    first_sl = _first_true(sl_hit)
    run_fav = np.maximum.accumulate(fav, axis=1)
    run_adv = np.maximum.accumulate(adv, axis=1)
    rows = np.arange(len(idx))
    exit_close = cl[:, -1]
    timeout_r = (direction * (exit_close - fill) - spread) / dsl
    end_index = idx + window + horizon

    results = []
    for tgt in target_atrs:
        if tgt <= 0:
            raise ValueError("target distance must be > 0")
        dtp = tgt * a
        first_tp = _first_true(fav >= (dtp + spread)[:, None])
        is_sl = (first_sl <= first_tp) & (first_sl < span)
        is_tp = (first_tp < first_sl) & (first_tp < span)
        outcome = np.where(is_tp, TP, np.where(is_sl, SL, TIMEOUT)).astype(np.int8)
        res = np.where(is_tp, first_tp, np.where(is_sl, first_sl, span - 1))
        r = np.where(is_tp, tgt / sl_atr, np.where(is_sl, -1.0, timeout_r))
        ambiguous = is_sl & (first_tp == first_sl)
        if side != 0:
            # SL touched on the fill bar: the order of fill and stop is unknown.
            ambiguous = ambiguous | (is_sl & (first_sl == 0))
        mfe = np.clip(run_fav[rows, res], 0, None) / dsl
        mae = np.clip(run_adv[rows, res], 0, None) / dsl
        results.append(
            Outcomes(
                index=idx,
                end_index=end_index,
                triggered=triggered,
                wait=wait,
                outcome=np.where(triggered, outcome, TIMEOUT).astype(np.int8),
                r=np.where(triggered, r, 0.0),
                bars=np.where(triggered, res + 1, 0),
                ambiguous=ambiguous & triggered,
                mfe_r=np.where(triggered, mfe, 0.0),
                mae_r=np.where(triggered, mae, 0.0),
                reward_risk=tgt / sl_atr,
            )
        )
    return results


# -- trend state per bar (causal) ----------------------------------------------------------


def trend_states(df: pd.DataFrame, cfg: AnalysisConfig) -> np.ndarray:
    """Step 4's trend classification evaluated at EVERY bar, using only bars <= i.

    Same four signals as `classify_trend` (close vs EMA-mid, EMA order, EMA-mid slope in
    ATR, swing structure from pivots CONFIRMED by bar i); up needs >= 3 up and 0 down.
    Returns UP / DOWN / SIDEWAYS, or NO_TREND where data is insufficient.
    """
    df = df.reset_index(drop=True)
    n = len(df)
    close = df["close"]
    fast = ema(close, cfg.ema_fast).to_numpy()
    mid = ema(close, cfg.ema_mid).to_numpy()
    slow = ema(close, cfg.ema_slow).to_numpy()
    a = atr_series(df, cfg.atr_period).to_numpy()
    c = close.to_numpy()
    lb = cfg.slope_lookback
    past_mid = np.full(n, np.nan)
    if n > lb:
        past_mid[lb:] = mid[:-lb]

    up = (c > mid).astype(int) + ((fast > mid) & (mid > slow)).astype(int)
    down = (c < mid).astype(int) + ((fast < mid) & (mid < slow)).astype(int)
    with np.errstate(invalid="ignore", divide="ignore"):
        slope = (mid - past_mid) / a
    up += slope > cfg.slope_flat_atr
    down += slope < -cfg.slope_flat_atr

    # Swing structure: last two highs and last two lows confirmed by bar i.
    pivots = find_pivots(df, cfg.pivot_window)
    struct = np.zeros(n, dtype=int)
    last = {}
    for kind in ("high", "low"):
        p = [x for x in pivots if x.kind == kind]
        cur = np.full(n, np.nan)
        prev = np.full(n, np.nan)
        for k, piv in enumerate(p):
            cur[piv.confirmed_index] = piv.price
            if k:
                prev[piv.confirmed_index] = p[k - 1].price
        last[kind] = (
            pd.Series(prev).ffill().to_numpy(),
            pd.Series(cur).ffill().to_numpy(),
        )
    (h0, h1), (l0, l1) = last["high"], last["low"]
    with np.errstate(invalid="ignore"):
        hh_hl = (h1 > h0) & (l1 > l0)
        lh_ll = (h1 < h0) & (l1 < l0)
    struct[hh_hl] = 1
    struct[lh_ll] = -1
    up += struct == 1
    down += struct == -1

    state = np.where((up >= 3) & (down == 0), UP, np.where((down >= 3) & (up == 0), DOWN, SIDEWAYS))
    enough = np.arange(n) + 1 >= cfg.ema_slow + lb
    valid = enough & np.isfinite(fast) & np.isfinite(mid) & np.isfinite(slow)
    valid &= np.isfinite(a) & (a > 0) & np.isfinite(past_mid)
    return np.where(valid, state, NO_TREND).astype(np.int8)


def relative_state(state: int, direction: int) -> str:
    """'with' / 'against' / 'neutral' / 'unknown' relative to the trade direction."""
    if state == NO_TREND:
        return "unknown"
    if state == SIDEWAYS:
        return "neutral"
    return "with" if state == direction else "against"
