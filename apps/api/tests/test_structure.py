"""Structure tests. Candles come from the SYNTHETIC TEST FIXTURE in synthetic_market.py
or are tiny hand-made frames; none of this is market data."""

import pandas as pd
import pytest

from app.analysis.config import AnalysisConfig
from app.analysis.indicators import compute_all
from app.analysis.structure import (
    Pivot,
    classify_trend,
    cluster_levels,
    find_pivots,
    market_structure,
    nearest_levels,
)
from tests.synthetic_market import h1_frame


def frame(highs, lows) -> pd.DataFrame:
    n = len(highs)
    return pd.DataFrame(
        {
            "open_time": [i * 3_600_000 for i in range(n)],
            "high": [float(h) for h in highs],
            "low": [float(x) for x in lows],
        }
    )


def test_pivot_needs_window_candles_on_both_sides() -> None:
    # Peak at index 3 (high 15) and trough at index 6 (low 2), window 2.
    df = frame([10, 11, 12, 15, 12, 11, 10, 11, 12], [8, 9, 10, 13, 10, 9, 2, 9, 10])
    pivots = find_pivots(df, 2)
    assert [(p.index, p.kind, p.price, p.confirmed_index) for p in pivots] == [
        (3, "high", 15.0, 5),
        (6, "low", 2.0, 8),
    ]
    # Cut off one candle: the trough at 6 is not yet confirmed (needs index 8).
    assert [p.index for p in find_pivots(df.iloc[:8], 2)] == [3]


def test_flat_top_gives_one_pivot() -> None:
    df = frame([1, 2, 5, 5, 2, 1], [0, 1, 4, 4, 1, 0])
    assert [p.index for p in find_pivots(df, 2) if p.kind == "high"] == [2]


def test_pivots_have_no_look_ahead() -> None:
    df = h1_frame("range", 300)
    full = find_pivots(df, 3)
    for m in (50, 97, 150, 233, 299):
        truncated = find_pivots(df.iloc[:m].reset_index(drop=True), 3)
        expected = [p for p in full if p.confirmed_index <= m - 1]
        assert truncated == expected, f"pivots at cut {m} differ"
        assert all(p.index <= m - 1 - 3 for p in truncated)


def test_market_structure_labels() -> None:
    def piv(kind, price, i):
        return Pivot(i, i, price, kind, i + 3)

    up = [piv("low", 10, 0), piv("high", 20, 1), piv("low", 12, 2), piv("high", 22, 3)]
    down = [piv("high", 22, 0), piv("low", 12, 1), piv("high", 20, 2), piv("low", 10, 3)]
    mixed = [piv("high", 20, 0), piv("low", 10, 1), piv("high", 22, 2), piv("low", 9, 3)]
    assert market_structure(up).label == "higher_highs_higher_lows"
    assert market_structure(down).label == "lower_highs_lower_lows"
    assert market_structure(mixed).label == "range"
    assert market_structure(up[:2]).label == "unclear"


def test_cluster_levels_and_nearest() -> None:
    pts = [(Pivot(i, i * 10, p, "high", i + 3), "H1") for i, p in enumerate([100.0, 100.4, 99.8, 105.0, 110.0, 110.3])]
    levels = cluster_levels(pts, tolerance=1.0)
    assert [(round(lv.price, 2), lv.touches) for lv in levels] == [(100.07, 3), (105.0, 1), (110.15, 2)]
    above, below = nearest_levels(levels, 104.0, 2)
    assert [round(lv.price, 2) for lv in above] == [105.0, 110.15]
    assert [round(lv.price, 2) for lv in below] == [100.07]


def test_range_fixture_produces_strong_levels() -> None:
    df = h1_frame("range", 300)
    piv = find_pivots(df, 3)
    atr = compute_all(df, AnalysisConfig())["atr"].iloc[-1]
    levels = cluster_levels([(p, "H1") for p in piv], 0.5 * atr)
    strong = sorted((lv for lv in levels if lv.touches >= 5), key=lambda lv: lv.price)
    # The synthetic range oscillates +/-0.2% around 60,000: one floor, one ceiling.
    assert len(strong) == 2
    assert strong[0].price == pytest.approx(60_000 * 0.998, rel=5e-4)
    assert strong[1].price == pytest.approx(60_000 * 1.002, rel=5e-4)


@pytest.mark.parametrize(
    ("kind", "cycle_hours", "expected"),
    [
        ("up", 48, "up"),
        ("down", 48, "down"),
        # A range must be a range at the H1 scale: a 12h oscillation. (A 48h cycle's
        # 24h up-leg is, correctly, a short uptrend on H1.)
        ("range", 12, "sideways"),
    ],
)
def test_trend_classification(kind: str, cycle_hours: int, expected: str) -> None:
    cfg = AnalysisConfig()
    df = h1_frame(kind, 1000, cycle_hours=cycle_hours)
    trend = classify_trend(df, compute_all(df, cfg), find_pivots(df, cfg.pivot_window), cfg)
    assert trend.direction == expected
    assert len(trend.reasons) >= 3


def test_trend_with_insufficient_data() -> None:
    cfg = AnalysisConfig()
    df = h1_frame("up", 150)
    ind = compute_all(df, cfg)
    assert ind["ema_slow"].isna().all()  # EMA200 needs 200 candles
    trend = classify_trend(df, ind, find_pivots(df, 3), cfg)
    assert trend.direction == "insufficient_data"
    assert "Need at least 210" in trend.reasons[0]
