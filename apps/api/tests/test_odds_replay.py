"""Phase A: replay engine. All price series here are SYNTHETIC TEST FIXTURES."""

import math

import numpy as np
import pandas as pd
import pytest

from app.analysis.config import DEFAULT_CONFIG
from app.analysis.indicators import compute_all
from app.analysis.structure import classify_trend, find_pivots
from app.odds.config import OddsConfig
from app.odds.replay import (
    DOWN,
    NO_TREND,
    SIDEWAYS,
    SL,
    TIMEOUT,
    TP,
    UP,
    Bars,
    eligible_indices,
    simulate,
    trend_states,
)
from app.odds.summary import summarize, summarize_pending
from tests.synthetic_market import h1_frame

CFG = OddsConfig()


def frame(close, high=None, low=None, open_=None) -> pd.DataFrame:
    close = np.asarray(close, dtype=float)
    open_ = np.r_[close[0], close[:-1]] if open_ is None else np.asarray(open_, float)
    high = np.maximum(open_, close) + 0.2 if high is None else np.asarray(high, float)
    low = np.minimum(open_, close) - 0.2 if low is None else np.asarray(low, float)
    n = len(close)
    return pd.DataFrame(
        {"open_time": np.arange(n, dtype="int64") * 3_600_000, "open": open_, "high": high,
         "low": low, "close": close, "volume": np.ones(n)}
    )


def flat(n: int, level: float = 100.0) -> pd.DataFrame:
    """Flat market, every bar 99.5-100.5: ATR exactly 1.0."""
    c = np.full(n, level)
    return frame(c, high=c + 0.5, low=c - 0.5, open_=c)


# -- deterministic trends ---------------------------------------------------------------


def test_steady_uptrend_buy_always_wins_and_sell_always_loses() -> None:
    bars = Bars.from_frame(frame(100 + np.arange(400.0)))
    buy = summarize(simulate(bars, +1, 1.0, [2.0], 48)[0], CFG)
    sell = summarize(simulate(bars, -1, 1.0, [2.0], 48)[0], CFG)
    assert buy.hit_rate == 1.0 and buy.loss_rate == 0.0
    assert sell.loss_rate == 1.0 and sell.hit_rate == 0.0
    assert buy.ev_r == pytest.approx(2.0) and sell.ev_r == pytest.approx(-1.0)


def test_steady_downtrend_buy_always_loses() -> None:
    bars = Bars.from_frame(frame(1000 - np.arange(400.0)))
    s = summarize(simulate(bars, +1, 1.0, [2.0], 48)[0], CFG)
    assert s.loss_rate == 1.0 and s.hit_rate == 0.0


# -- random walk: P(TP before SL) = sl / (sl + tp) ------------------------------------------


@pytest.mark.parametrize(("sl", "tp"), [(1.0, 2.0), (1.5, 1.5), (2.0, 1.0)])
def test_driftless_random_walk_matches_gamblers_ruin(sl: float, tp: float) -> None:
    """For a driftless continuous walk the chance of reaching +tp before -sl is
    sl / (sl + tp). Bars are built from 50 sub-steps so highs/lows are close to the
    true path extremes. Tolerance 0.02: with ~60,000 trials and n_eff ~ 10,000 the
    standard error is ~0.005, and the remaining bias (sub-step sampling of extremes,
    same-bar ties counted as SL, ATR varying a little from bar to bar) is about 0.01."""
    rng = np.random.default_rng(12345)
    bars_n, sub = 60_000, 50
    path = 1000 + np.cumsum(rng.normal(0, 1, bars_n * sub)).reshape(bars_n, sub)
    close = path[:, -1]
    open_ = np.r_[1000, close[:-1]]
    high = np.maximum(path.max(axis=1), open_)
    low = np.minimum(path.min(axis=1), open_)
    bars = Bars.from_frame(frame(close, high, low, open_))
    o = simulate(bars, +1, sl, [tp], horizon=2000)[0]
    resolved = o.outcome != TIMEOUT
    rate = float((o.outcome[resolved] == TP).mean())
    assert rate == pytest.approx(sl / (sl + tp), abs=0.02)
    assert resolved.mean() > 0.99


# -- same-bar ambiguity, timeout, warm-up, spread ------------------------------------------------


def test_bar_touching_both_counts_as_sl_and_is_flagged() -> None:
    df = flat(60)
    df.loc[40, ["high", "low"]] = [110.0, 90.0]  # reaches both +2 ATR and -1 ATR
    o = simulate(Bars.from_frame(df), +1, 1.0, [2.0], 10)[0]
    i = int(np.flatnonzero(o.index == 39)[0])
    assert o.outcome[i] == SL and o.ambiguous[i] and o.bars[i] == 1
    # The ATR rose after the wide bar, so these use a different ATR; but trial 30 sees
    # the wide bar 10 bars later, still within its horizon.
    j = int(np.flatnonzero(o.index == 30)[0])
    assert o.outcome[j] == SL and o.ambiguous[j]


def test_timeout_records_realised_r() -> None:
    df = flat(80)
    df.loc[60, "close"] = 100.4  # last bar of trial 50's 10-bar horizon closes higher
    o = simulate(Bars.from_frame(df), +1, 1.0, [2.0], 10)[0]
    i = int(np.flatnonzero(o.index == 50)[0])
    assert o.outcome[i] == TIMEOUT and o.bars[i] == 10
    assert o.r[i] == pytest.approx(0.4)  # (100.4 - 100.0) / 1 ATR


def test_atr_warm_up_bars_are_excluded() -> None:
    bars = Bars.from_frame(flat(100))
    idx = eligible_indices(bars, 10)
    assert idx[0] == 14  # first ATR14 value (Wilder) is at index 14
    assert idx[-1] == 100 - 10 - 1  # needs 10 later bars
    assert np.isnan(bars.atr[:14]).all()


def test_spread_needs_extra_move_for_target_and_less_for_stop() -> None:
    df = flat(60)
    df.loc[41, "high"] = 102.1  # +2.1 from the 100 close of bar 40
    bars = Bars.from_frame(df)
    no_spread = simulate(bars, +1, 1.0, [2.0], 5)[0]
    with_spread = simulate(bars, +1, 1.0, [2.0], 5, spread_atr=0.2)[0]
    i = int(np.flatnonzero(no_spread.index == 40)[0])
    assert no_spread.outcome[i] == TP
    assert with_spread.outcome[i] == TIMEOUT  # needed +2.2
    assert with_spread.r[i] == pytest.approx(-0.2)  # flat exit pays the spread
    # Stop: low 99.5 is 0.5 below; with spread 0.6 the bid reaches SL at 1 - 0.6 = 0.4.
    assert simulate(bars, +1, 1.0, [2.0], 5, spread_atr=0.6)[0].outcome[i] == SL


# -- pending orders ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("order_type", "direction", "trigger_bar_hl", "then"),
    [
        ("BUY_STOP", +1, (101.3, 99.6), 103.5),  # above: triggers at 101, TP 103
        ("SELL_LIMIT", -1, (101.3, 99.6), 98.5),  # above: triggers at 101, TP 99
        ("BUY_LIMIT", +1, (100.4, 98.7), 101.5),  # below: triggers at 99, TP 101
        ("SELL_STOP", -1, (100.4, 98.7), 96.5),  # below: triggers at 99, TP 97
    ],
)
def test_pending_orders_trigger_on_the_correct_side(order_type, direction, trigger_bar_hl, then) -> None:
    df = flat(80)
    k = 45
    df.loc[k, ["high", "low"]] = trigger_bar_hl
    # Next bar moves to the target.
    df.loc[k + 1, ["high", "low"]] = (max(then, 100.0), min(then, 100.0))  # clear of the SL
    bars = Bars.from_frame(df)
    o = simulate(bars, direction, 1.5, [2.0], 10, order_type=order_type, entry_atr=1.0,
                 trigger_window=5)[0]
    i = int(np.flatnonzero(o.index == k - 2)[0])  # signal two bars before the trigger
    assert o.triggered[i] and o.wait[i] == 2
    assert o.outcome[i] == TP
    # Far from the trigger bar: never triggers, counts as 0 R (not a loss).
    j = int(np.flatnonzero(o.index == 20)[0])
    assert not o.triggered[j] and o.r[j] == 0.0
    p = summarize_pending(o, CFG)
    assert 0 < p.p_triggered < 0.2
    assert p.given_triggered.n == p.n_triggered


def test_wrong_side_never_triggers() -> None:
    df = flat(80)
    df.loc[45, ["high", "low"]] = (100.4, 98.7)  # only a dip below
    o = simulate(Bars.from_frame(df), +1, 1.0, [2.0], 10, order_type="BUY_STOP",
                 entry_atr=1.0, trigger_window=5)[0]
    assert not o.triggered.any()


def test_target_on_the_trigger_bar_is_not_counted() -> None:
    df = flat(80)
    df.loc[45, ["high", "low"]] = (104.0, 99.6)  # triggers BUY STOP at 101 and spikes to 104
    o = simulate(Bars.from_frame(df), +1, 1.0, [2.0], 10, order_type="BUY_STOP",
                 entry_atr=1.0, trigger_window=5)[0]
    i = int(np.flatnonzero(o.index == 44)[0])
    assert o.triggered[i] and o.outcome[i] != TP


def test_gap_through_stop_fills_at_the_open() -> None:
    df = flat(80)
    df.loc[45, ["open", "high", "low", "close"]] = (102.0, 102.3, 101.8, 102.0)
    o = simulate(Bars.from_frame(df), +1, 1.0, [3.0], 3, order_type="BUY_STOP",
                 entry_atr=1.0, trigger_window=5)[0]
    i = int(np.flatnonzero(o.index == 44)[0])
    # Filled at 102 (not 101); afterwards flat at 100 -> SL at 101 hit on the next bar.
    assert o.triggered[i] and o.outcome[i] == SL


# -- no look-ahead -------------------------------------------------------------------------------------


def test_outcomes_do_not_change_when_later_bars_change() -> None:
    rng = np.random.default_rng(3)
    close = 1000 + np.cumsum(rng.normal(0, 2, 3000))
    df = frame(close)
    base = simulate(Bars.from_frame(df), +1, 1.0, [1.5, 3.0], 48)
    cut = 2000
    altered = df.copy()
    altered.loc[cut:, ["open", "high", "low", "close"]] *= 1.3  # rewrite the future
    after = simulate(Bars.from_frame(altered), +1, 1.0, [1.5, 3.0], 48)
    for a, b in zip(base, after, strict=True):
        safe = a.end_index < cut
        assert safe.sum() > 1500
        n = int(safe.sum())
        for name in ("outcome", "r", "bars", "ambiguous", "mfe_r"):
            assert np.array_equal(getattr(a, name)[:n], getattr(b, name)[:n]), name


def test_trend_state_matches_step4_on_truncated_history() -> None:
    df = h1_frame("up", 700)
    states = trend_states(df, DEFAULT_CONFIG)
    codes = {"up": UP, "down": DOWN, "sideways": SIDEWAYS, "insufficient_data": NO_TREND}
    for i in (150, 300, 450, 699):
        part = df.iloc[: i + 1].reset_index(drop=True)
        expected = classify_trend(part, compute_all(part, DEFAULT_CONFIG),
                                  find_pivots(part, DEFAULT_CONFIG.pivot_window), DEFAULT_CONFIG)
        assert states[i] == codes[expected.direction], i
    # Changing the future leaves past states untouched.
    altered = df.copy()
    altered.loc[500:, ["open", "high", "low", "close"]] *= 0.8
    assert np.array_equal(trend_states(altered, DEFAULT_CONFIG)[:500 - 4], states[:500 - 4])


# -- statistics ---------------------------------------------------------------------------------------------


def test_ev_and_intervals_arithmetic() -> None:
    df = flat(200)
    o = simulate(Bars.from_frame(df), +1, 1.0, [2.0], 5)[0]
    n = len(o)
    o.outcome[:] = TP
    o.outcome[n // 4 :] = SL
    o.r[:] = np.where(o.outcome == TP, 2.0, -1.0)
    o.bars[:] = 4
    s = summarize(o, CFG)
    p = (n // 4) / n
    assert s.hit_rate == pytest.approx(p)
    assert s.ev_r == pytest.approx(p * 2 - (1 - p))
    assert s.break_even == pytest.approx(1 / 3)
    assert s.n_eff == pytest.approx(n / 4)
    assert s.hit_ci[0] < p < s.hit_ci[1]


def test_too_few_cases_flag() -> None:
    o = simulate(Bars.from_frame(flat(40)), +1, 1.0, [2.0], 5)[0]
    s = summarize(o, CFG)
    assert s.n < CFG.min_trials and s.too_few
    empty = summarize(o, CFG, np.zeros(len(o), dtype=bool))
    assert empty.n == 0 and empty.too_few and math.isnan(empty.hit_rate)


def test_stop_order_fill_bar_counts_the_stop_only_if_it_closes_beyond_it() -> None:
    """SELL STOP at 99 (1 ATR below 100), SL 1.5 ATR above the fill (100.5). The fill
    bar falls from 101.5: its high came BEFORE the fill, so it is not a stop-out unless
    the bar closes above the SL."""
    df = flat(80)
    df.loc[45, ["open", "high", "low", "close"]] = (100.0, 101.5, 98.6, 98.8)
    o = simulate(Bars.from_frame(df), -1, 1.5, [2.0], 10, order_type="SELL_STOP",
                 entry_atr=1.0, trigger_window=5)[0]
    i = int(np.flatnonzero(o.index == 44)[0])
    assert o.triggered[i] and not (o.outcome[i] == SL and o.bars[i] == 1)
    df.loc[45, "close"] = 100.7  # ...but closing above the SL is a certain stop-out
    o = simulate(Bars.from_frame(df), -1, 1.5, [2.0], 10, order_type="SELL_STOP",
                 entry_atr=1.0, trigger_window=5)[0]
    assert o.outcome[i] == SL and o.bars[i] == 1 and o.ambiguous[i]


def test_limit_order_fill_bar_counts_the_stop_conservatively() -> None:
    """BUY LIMIT at 99, SL 1 ATR below the fill (98): a dip to 97.8 on the fill bar is a
    stop-out even though the bar closes back at 100."""
    df = flat(80)
    df.loc[45, ["open", "high", "low", "close"]] = (100.0, 100.4, 97.8, 100.0)
    o = simulate(Bars.from_frame(df), +1, 1.0, [2.0], 10, order_type="BUY_LIMIT",
                 entry_atr=1.0, trigger_window=5)[0]
    i = int(np.flatnonzero(o.index == 44)[0])
    assert o.outcome[i] == SL and o.bars[i] == 1 and o.ambiguous[i]


# -- EV breakdown and stop-fill policy -----------------------------------------------------------


@pytest.mark.parametrize(
    ("order_type", "direction", "spread"),
    [("MARKET", +1, 0.0), ("MARKET", -1, 0.1), ("SELL_STOP", -1, 0.0), ("BUY_LIMIT", +1, 0.05)],
)
def test_ev_equals_outcome_breakdown(order_type, direction, spread) -> None:
    """EV = TP% x RR - SL% x 1R + timeout% x mean timeout R, exactly."""
    rng = np.random.default_rng(21)
    close = 1000 + np.cumsum(rng.normal(0.05 * direction, 2, 5000))
    bars = Bars.from_frame(frame(close))
    o = simulate(bars, direction, 1.5, [3.0], 24, order_type=order_type, entry_atr=1.0,
                 trigger_window=12, spread_atr=spread)[0]
    s = summarize(o, CFG)
    assert s.timeout_rate > 0.01  # the timeout term is actually exercised
    rr = 3.0 / 1.5
    by_formula = s.hit_rate * rr - s.loss_rate * 1.0 + s.timeout_rate * s.timeout_mean_r
    assert s.ev_r == pytest.approx(by_formula, abs=1e-12)
    assert s.ev_r == pytest.approx(s.ev_from_tp + s.ev_from_sl + s.ev_from_timeout, abs=1e-12)
    assert s.ev_from_tp == pytest.approx(s.hit_rate * rr)
    assert s.ev_from_sl == pytest.approx(-s.loss_rate)


def test_stop_fill_bar_policies() -> None:
    """SELL STOP at 99, SL 100.5. The fill bar's high (101.5) came before the fill and
    the bar closes at 98.8: a stop-out only under the conservative policy."""
    df = flat(80)
    df.loc[45, ["open", "high", "low", "close"]] = (100.0, 101.5, 98.6, 98.8)
    kw = {"order_type": "SELL_STOP", "entry_atr": 1.0, "trigger_window": 5}
    bars = Bars.from_frame(df)
    new = simulate(bars, -1, 1.5, [2.0], 10, stop_fill_policy="close_beyond_sl", **kw)[0]
    old = simulate(bars, -1, 1.5, [2.0], 10, stop_fill_policy="conservative", **kw)[0]
    i = int(np.flatnonzero(new.index == 44)[0])
    assert not (new.outcome[i] == SL and new.bars[i] == 1)
    assert old.outcome[i] == SL and old.bars[i] == 1 and old.ambiguous[i]
    # Limit orders behave the same under both policies.
    df2 = flat(80)
    df2.loc[45, ["open", "high", "low", "close"]] = (100.0, 100.4, 97.8, 100.0)
    lim = {"order_type": "BUY_LIMIT", "entry_atr": 1.0, "trigger_window": 5}
    a = simulate(Bars.from_frame(df2), +1, 1.0, [2.0], 10, stop_fill_policy="close_beyond_sl", **lim)[0]
    b = simulate(Bars.from_frame(df2), +1, 1.0, [2.0], 10, stop_fill_policy="conservative", **lim)[0]
    assert np.array_equal(a.outcome, b.outcome) and np.array_equal(a.r, b.r)
    with pytest.raises(ValueError):
        simulate(bars, -1, 1.5, [2.0], 10, stop_fill_policy="optimistic", **kw)


def test_policy_config_is_validated() -> None:
    from dataclasses import replace

    assert CFG.stop_fill_bar_policy == "close_beyond_sl"
    assert replace(CFG, stop_fill_bar_policy="conservative").stop_fill_bar_policy == "conservative"
    with pytest.raises(ValueError):
        replace(CFG, stop_fill_bar_policy="optimistic")
