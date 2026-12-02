"""Indicator tests against HAND-COMPUTED references.

How the references were produced: each expected value below was worked out by hand
from the definitions in app/analysis/indicators.py, step by step, using exact
fractions where possible (shown in the comments) and then converted to decimals.
Small periods (2-3) keep the arithmetic checkable on paper.
"""

import math

import numpy as np
import pandas as pd
import pytest

from app.analysis.indicators import atr, bollinger, ema, macd, rsi, volume_ratio

S = pd.Series


def approx(values, expected, tol=1e-6):
    got = list(values)
    assert len(got) == len(expected)
    for g, e in zip(got, expected, strict=True):
        if e is None:
            assert math.isnan(g), f"expected NaN, got {g}"
        else:
            assert g == pytest.approx(e, abs=tol)


def test_ema_reference() -> None:
    # EMA(3), alpha = 2/(3+1) = 0.5, seeded with SMA of first 3 at index 2.
    # idx2 = (10+11+13)/3 = 34/3            = 11.333333
    # idx3 = 0.5*12 + 0.5*34/3 = 35/3       = 11.666667
    # idx4 = 0.5*15 + 0.5*35/3 = 40/3       = 13.333333
    approx(ema(S([10, 11, 13, 12, 15.0]), 3), [None, None, 34 / 3, 35 / 3, 40 / 3])


def test_rsi_wilder_reference() -> None:
    # RSI(3) closes 10, 11, 13, 12, 15, 14 -> changes +1, +2, -1, +3, -1
    # idx3: avg gain (1+2+0)/3 = 1, avg loss (0+0+1)/3 = 1/3, RS = 3, RSI = 75
    # idx4: gain (1*2+3)/3 = 5/3, loss (1/3*2+0)/3 = 2/9, RS = 7.5, RSI = 100-100/8.5
    # idx5: gain (5/3*2+0)/3 = 10/9, loss (2/9*2+1)/3 = 13/27, RS = 30/13, RSI = 100-1300/43
    approx(
        rsi(S([10, 11, 13, 12, 15, 14.0]), 3),
        [None, None, None, 75.0, 100 - 100 / 8.5, 100 - 1300 / 43],
    )


def test_rsi_edge_values() -> None:
    assert rsi(S([1, 2, 3, 4, 5.0]), 3).iloc[-1] == 100.0  # no losses
    assert rsi(S([5, 5, 5, 5, 5.0]), 3).iloc[-1] == 50.0  # flat


def test_macd_reference() -> None:
    # MACD(fast=2, slow=3, signal=2) on closes 10, 11, 13, 12, 15.
    # EMA2 (alpha 2/3): idx1 10.5, idx2 73/6, idx3 217/18, idx4 757/54
    # EMA3 (alpha 1/2): idx2 34/3, idx3 35/3, idx4 40/3
    # MACD: idx2 5/6, idx3 7/18, idx4 37/54
    # Signal = EMA2 of MACD seeded at idx3 with (5/6 + 7/18)/2 = 11/18;
    #          idx4 = 2/3*37/54 + 1/3*11/18 = 107/162
    # Hist idx4 = 37/54 - 107/162 = 2/81
    m = macd(S([10, 11, 13, 12, 15.0]), fast=2, slow=3, signal=2)
    approx(m["macd"], [None, None, 5 / 6, 7 / 18, 37 / 54])
    approx(m["signal"], [None, None, None, 11 / 18, 107 / 162])
    approx(m["hist"], [None, None, None, 7 / 18 - 11 / 18, 2 / 81])


def test_atr_wilder_reference_including_gap() -> None:
    # (high, low, close); TR uses the previous close.
    df = pd.DataFrame(
        {
            "high": [10, 11, 12, 14, 13, 16.0],
            "low": [8, 9, 10, 11, 9, 15.0],
            "close": [9, 10, 11, 13, 10, 15.5],
        }
    )
    # TR: idx1 max(2, |11-9|, |9-9|) = 2; idx2 = 2; idx3 max(3, 3, 0) = 3;
    #     idx4 max(4, |13-13|, |9-13|) = 4; idx5 gap: max(1, |16-10|, |15-10|) = 6
    # ATR(3): idx3 = (2+2+3)/3 = 7/3; idx4 = (7/3*2+4)/3 = 26/9; idx5 = (26/9*2+6)/3 = 106/27
    approx(atr(df, 3), [None, None, None, 7 / 3, 26 / 9, 106 / 27])


def test_bollinger_reference() -> None:
    # BB(3, 2) on 10, 11, 13, 12 with population std.
    # idx2: mean 34/3, var (16/9 + 1/9 + 25/9)/3 = 14/9, std sqrt(14/9)
    # idx3: mean 12, var (1+1+0)/3 = 2/3, std sqrt(2/3); %B = 0.5 (close == mean)
    bb = bollinger(S([10, 11, 13, 12.0]), 3, 2.0)
    std2, std3 = math.sqrt(14 / 9), math.sqrt(2 / 3)
    approx(bb["middle"], [None, None, 34 / 3, 12])
    approx(bb["upper"], [None, None, 34 / 3 + 2 * std2, 12 + 2 * std3])
    approx(bb["lower"], [None, None, 34 / 3 - 2 * std2, 12 - 2 * std3])
    approx(bb["percent_b"], [None, None, (13 - (34 / 3 - 2 * std2)) / (4 * std2), 0.5])


def test_volume_ratio_reference() -> None:
    # Ratio to the mean of the PREVIOUS 3 volumes:
    # idx3 = 40 / ((10+20+30)/3) = 2.0 ; idx4 = 5 / ((20+30+40)/3) = 1/6
    approx(volume_ratio(S([10, 20, 30, 40, 5.0]), 3), [None, None, None, 2.0, 1 / 6])


@pytest.mark.parametrize("n", [0, 1, 2])
def test_not_enough_candles_gives_nan_not_a_wrong_number(n: int) -> None:
    close = S(np.arange(1, n + 1, dtype=float))
    df = pd.DataFrame({"high": close + 1, "low": close - 1, "close": close})
    for out in (
        ema(close, 3),
        rsi(close, 3),
        atr(df, 3),
        bollinger(close, 3)["middle"],
        macd(close, 2, 3, 2)["signal"],
        volume_ratio(close, 3),
    ):
        assert len(out) == n
        assert out.isna().all()


def test_exactly_period_candles() -> None:
    # EMA/BB need n values; RSI/ATR need n+1 (they use changes / previous close).
    close = S([1.0, 2.0, 3.0])
    df = pd.DataFrame({"high": close, "low": close, "close": close})
    assert ema(close, 3).iloc[-1] == 2.0
    assert not math.isnan(bollinger(close, 3)["middle"].iloc[-1])
    assert rsi(close, 3).isna().all()
    assert atr(df, 3).isna().all()


def test_index_is_preserved() -> None:
    close = S([10, 11, 13, 12, 15.0], index=[5, 6, 7, 8, 9])
    assert list(ema(close, 3).index) == [5, 6, 7, 8, 9]
    assert list(rsi(close, 3).index) == [5, 6, 7, 8, 9]
