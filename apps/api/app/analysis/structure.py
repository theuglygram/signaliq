"""Price structure: swing pivots, market structure, support/resistance, trend.

No look-ahead: a pivot at candle i is only reported once `window` later candles
have CLOSED, and it uses no data after candle i + window. Running on a truncated
history therefore gives exactly the pivots that were confirmed at that time.
"""

import math
from dataclasses import dataclass, field
from typing import Literal

import pandas as pd

from app.analysis.config import AnalysisConfig

PivotKind = Literal["high", "low"]
StructureLabel = Literal[
    "higher_highs_higher_lows", "lower_highs_lower_lows", "range", "unclear"
]
TrendDirection = Literal["up", "down", "sideways", "insufficient_data"]


@dataclass(frozen=True)
class Pivot:
    index: int  # row position in the candle frame
    open_time: int
    price: float
    kind: PivotKind
    confirmed_index: int  # first candle whose close confirms the pivot


@dataclass(frozen=True)
class MarketStructure:
    label: StructureLabel
    highs: tuple[float, ...]  # last two swing highs, oldest first
    lows: tuple[float, ...]


@dataclass
class Level:
    price: float
    touches: int
    first_touch_time: int
    last_touch_time: int
    kinds: set[str] = field(default_factory=set)
    timeframes: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class TrendResult:
    direction: TrendDirection
    reasons: list[str]
    structure: StructureLabel
    up_signals: int
    down_signals: int


def fmt(x: float, decimals: int = 2) -> str:
    return f"{x:,.{decimals}f}"


# -- pivots ----------------------------------------------------------------------------


def find_pivots(df: pd.DataFrame, window: int) -> list[Pivot]:
    """Fractal swing highs/lows with `window` candles on each side.

    High pivot: strictly above the `window` highs before it and >= the `window` after
    it (strict on the left so a flat top yields one pivot, not several).
    """
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    times = df["open_time"].to_numpy()
    n = len(df)
    pivots: list[Pivot] = []
    for i in range(window, n - window):
        left_h, right_h = highs[i - window : i], highs[i + 1 : i + window + 1]
        left_l, right_l = lows[i - window : i], lows[i + 1 : i + window + 1]
        if highs[i] > left_h.max() and highs[i] >= right_h.max():
            pivots.append(Pivot(i, int(times[i]), float(highs[i]), "high", i + window))
        if lows[i] < left_l.min() and lows[i] <= right_l.min():
            pivots.append(Pivot(i, int(times[i]), float(lows[i]), "low", i + window))
    return pivots


def market_structure(pivots: list[Pivot]) -> MarketStructure:
    highs = [p.price for p in pivots if p.kind == "high"][-2:]
    lows = [p.price for p in pivots if p.kind == "low"][-2:]
    if len(highs) < 2 or len(lows) < 2:
        return MarketStructure("unclear", tuple(highs), tuple(lows))
    hh, hl = highs[1] > highs[0], lows[1] > lows[0]
    lh, ll = highs[1] < highs[0], lows[1] < lows[0]
    if hh and hl:
        label: StructureLabel = "higher_highs_higher_lows"
    elif lh and ll:
        label = "lower_highs_lower_lows"
    else:
        label = "range"
    return MarketStructure(label, tuple(highs), tuple(lows))


# -- support / resistance ---------------------------------------------------------------


def cluster_levels(pivots: list[tuple[Pivot, str]], tolerance: float) -> list[Level]:
    """Merge pivots whose prices lie within `tolerance` of a group's lowest price.

    Each level's price is the mean of its pivots; touches = number of pivots.
    """
    if not pivots or not (tolerance > 0):
        return []
    ordered = sorted(pivots, key=lambda pt: pt[0].price)
    groups: list[list[tuple[Pivot, str]]] = [[ordered[0]]]
    for item in ordered[1:]:
        if item[0].price - groups[-1][0][0].price <= tolerance:
            groups[-1].append(item)
        else:
            groups.append([item])
    levels = []
    for g in groups:
        prices = [p.price for p, _ in g]
        times = [p.open_time for p, _ in g]
        levels.append(
            Level(
                price=sum(prices) / len(prices),
                touches=len(g),
                first_touch_time=min(times),
                last_touch_time=max(times),
                kinds={p.kind for p, _ in g},
                timeframes={tf for _, tf in g},
            )
        )
    return levels


def nearest_levels(
    levels: list[Level], price: float, per_side: int
) -> tuple[list[Level], list[Level]]:
    """(above, below), each sorted nearest first."""
    above = sorted((lv for lv in levels if lv.price > price), key=lambda lv: lv.price)
    below = sorted((lv for lv in levels if lv.price < price), key=lambda lv: -lv.price)
    return above[:per_side], below[:per_side]


# -- trend -------------------------------------------------------------------------------


def classify_trend(
    df: pd.DataFrame,
    ind: pd.DataFrame,
    pivots: list[Pivot],
    cfg: AnalysisConfig,
    decimals: int = 2,
) -> TrendResult:
    """Up / down / sideways from four signals; reasons list every signal.

    Signals: close vs EMA-mid, EMA order (fast/mid/slow), EMA-mid slope over
    `slope_lookback` candles (in ATRs), and swing structure. Up needs >= 3 up
    signals and none down (mirror for down); anything else is sideways. This is a
    classification of what the chart shows, not a forecast.
    """
    structure = market_structure(pivots)
    needed = cfg.ema_slow + cfg.slope_lookback
    if len(df) < needed:
        return TrendResult(
            "insufficient_data",
            [f"Need at least {needed} closed candles for EMA{cfg.ema_slow}; have {len(df)}."],
            structure.label,
            0,
            0,
        )
    last = ind.iloc[-1]
    close = float(df["close"].iloc[-1])
    fast, mid, slow, atr_v = (float(last[c]) for c in ("ema_fast", "ema_mid", "ema_slow", "atr"))
    past_mid = float(ind["ema_mid"].iloc[-1 - cfg.slope_lookback])
    if any(math.isnan(v) for v in (fast, mid, slow, atr_v, past_mid)) or atr_v <= 0:
        return TrendResult(
            "insufficient_data", ["Indicators not available yet."], structure.label, 0, 0
        )

    up = down = 0
    reasons: list[str] = []
    def f(v: float) -> str:
        return fmt(v, decimals)

    if close > mid:
        up += 1
        reasons.append(f"Close {f(close)} is above EMA{cfg.ema_mid} {f(mid)}.")
    elif close < mid:
        down += 1
        reasons.append(f"Close {f(close)} is below EMA{cfg.ema_mid} {f(mid)}.")

    names = f"EMA{cfg.ema_fast}/{cfg.ema_mid}/{cfg.ema_slow}"
    if fast > mid > slow:
        up += 1
        reasons.append(f"{names} stacked upward ({f(fast)} > {f(mid)} > {f(slow)}).")
    elif fast < mid < slow:
        down += 1
        reasons.append(f"{names} stacked downward ({f(fast)} < {f(mid)} < {f(slow)}).")
    else:
        reasons.append(f"{names} not in order ({f(fast)}, {f(mid)}, {f(slow)}).")

    slope_atr = (mid - past_mid) / atr_v
    span = f"over {cfg.slope_lookback} candles"
    if slope_atr > cfg.slope_flat_atr:
        up += 1
        reasons.append(f"EMA{cfg.ema_mid} rising {slope_atr:.2f} ATR {span}.")
    elif slope_atr < -cfg.slope_flat_atr:
        down += 1
        reasons.append(f"EMA{cfg.ema_mid} falling {abs(slope_atr):.2f} ATR {span}.")
    else:
        reasons.append(f"EMA{cfg.ema_mid} flat ({slope_atr:+.2f} ATR {span}).")

    if structure.label == "higher_highs_higher_lows":
        up += 1
        reasons.append("Swings make higher highs and higher lows.")
    elif structure.label == "lower_highs_lower_lows":
        down += 1
        reasons.append("Swings make lower highs and lower lows.")
    elif structure.label == "range":
        reasons.append("Swings are mixed (range).")
    else:
        reasons.append("Not enough confirmed swings to read structure.")

    if up >= 3 and down == 0:
        direction: TrendDirection = "up"
    elif down >= 3 and up == 0:
        direction = "down"
    else:
        direction = "sideways"
    return TrendResult(direction, reasons, structure.label, up, down)
