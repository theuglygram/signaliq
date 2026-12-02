"""Phase B: exit-level table, verdict, validation. SYNTHETIC TEST FIXTURES only."""

from dataclasses import replace
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from app.analysis.config import DEFAULT_CONFIG
from app.analysis.models import CheckOut
from app.analysis.structure import Level
from app.odds.config import OddsConfig
from app.odds.engine import (
    OddsUnavailable,
    SignalSpec,
    build_context,
    classify,
    compute_odds,
)
from app.odds.models import Interval
from app.odds.replay import Bars, trend_states
from app.odds.validation import build_combos, estimates_at, validate

OCFG = OddsConfig()


def random_walk(n: int = 6000, seed: int = 1, drift: float = 0.0, start: float = 1000.0) -> pd.DataFrame:
    """SYNTHETIC: a random walk with OHLC from 12 sub-steps per bar."""
    rng = np.random.default_rng(seed)
    path = start + np.cumsum(rng.normal(drift, 1.0, n * 12)).reshape(n, 12)
    close = path[:, -1]
    open_ = np.r_[start, close[:-1]]
    return pd.DataFrame(
        {
            "open_time": np.arange(n, dtype="int64") * 3_600_000,
            "open": open_,
            "high": np.maximum(path.max(axis=1), open_),
            "low": np.minimum(path.min(axis=1), open_),
            "close": close,
            "volume": np.ones(n),
        }
    )


@pytest.fixture(scope="module")
def walk() -> pd.DataFrame:
    return random_walk()


def ctx_for(df, levels=(), ocfg=OCFG):
    return build_context(df, "H1", 48, DEFAULT_CONFIG, ocfg, list(levels))


def spec_for(ctx, direction=+1, sl_atr=1.0, tps=(), lot=Decimal("0.5"), order_type="MARKET",
             entry_offset_atr=0.0, contract=Decimal(1)):
    live = float(ctx.bars.close[-1])
    entry = live + entry_offset_atr * ctx.atr_now
    return SignalSpec(
        direction=direction, order_type=order_type, entry=entry,
        stop_loss=entry - direction * sl_atr * ctx.atr_now,
        take_profits=tuple(entry + direction * k * ctx.atr_now for k in tps),
        live_price=live, lot=lot, contract_size=contract,
    )


# -- exit table ---------------------------------------------------------------------------


def test_exit_table_without_tp(walk) -> None:
    live = float(walk["close"].iloc[-1])
    ctx = ctx_for(walk, [Level(live + 30, 3, 0, 0), Level(live + 60, 2, 0, 0), Level(live - 30, 4, 0, 0)])
    res = compute_odds(ctx, spec_for(ctx), [], None)
    labels = [lv.label for lv in res.exit_levels]
    assert labels[:7] == ["1R", "1.5R", "2R", "3R", "1 ATR", "2 ATR", "3 ATR"]
    assert labels[7:] == ["Resistance (3 touches)", "Resistance (2 touches)"]  # profit side only
    assert sum(lv.best_ev for lv in res.exit_levels) == 1
    best = next(lv for lv in res.exit_levels if lv.best_ev)
    assert best.stats.ev_r == max(lv.stats.ev_r for lv in res.exit_levels)
    for lv in res.exit_levels:
        s = lv.stats
        assert s.break_even == pytest.approx(1 / (1 + lv.reward_risk), rel=1e-3)
        assert lv.not_distinguishable == (s.hit_ci.low <= s.break_even <= s.hit_ci.high)
        assert s.n > 5000 and 0 < s.n_eff < s.n
    # Driftless walk: nothing should look clearly profitable.
    assert res.verdict.reference == "2R"
    assert res.verdict.label in ("near_break_even", "below_break_even")


def test_given_tp_is_the_reference_and_usd_arithmetic(walk) -> None:
    """BTC example: lot 0.5, contract 1, SL 1,400 points -> $700 risk."""
    ctx = ctx_for(walk)
    spec = spec_for(ctx, tps=(2.0,))
    spec = replace(spec, stop_loss=spec.entry - 1400 * 1, take_profits=(spec.entry + 2800,))
    assert spec.risk_usd == pytest.approx(700.0)
    # Use realistic ATR units: scale distances to this walk by setting SL = 1 ATR instead.
    spec = spec_for(ctx, tps=(2.0,))
    res = compute_odds(ctx, spec, [], None)
    tp = res.exit_levels[0]
    assert tp.label == "TP1" and res.verdict.reference == "TP1"
    risk = spec.risk_usd
    assert risk == pytest.approx(0.5 * ctx.atr_now, rel=1e-6)
    assert tp.profit_usd == pytest.approx(0.5 * 2 * ctx.atr_now, abs=0.01)
    assert tp.stats.ev_usd == pytest.approx(round(tp.stats.ev_r * risk, 2), abs=0.01)


def test_wrong_side_inputs_are_rejected(walk) -> None:
    ctx = ctx_for(walk)
    spec = spec_for(ctx)
    with pytest.raises(OddsUnavailable):
        compute_odds(ctx, replace(spec, stop_loss=spec.entry + 5), [], None)
    pend = spec_for(ctx, order_type="BUY_STOP", entry_offset_atr=-1.0)  # buy stop BELOW price
    with pytest.raises(OddsUnavailable, match="wrong side of the live price"):
        compute_odds(ctx, pend, [], None)


def test_pending_order_figures(walk) -> None:
    ctx = ctx_for(walk)
    res = compute_odds(ctx, spec_for(ctx, order_type="BUY_STOP", entry_offset_atr=1.0, tps=(2.0,)), [], None)
    p = res.pending
    assert p is not None and p.order_type == "BUY_STOP"
    assert 0 < p.p_triggered < 1 and p.n_triggered == res.baseline.n
    assert p.combined_hit_rate == pytest.approx(p.p_triggered * res.baseline.hit_rate, abs=1e-9)


# -- verdict ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ci", "be", "label"),
    [
        ((0.41, 0.50), 0.40, "above_break_even"),
        ((0.40, 0.50), 0.40, "near_break_even"),  # touching the edge is not "above"
        ((0.30, 0.40), 0.40, "near_break_even"),
        ((0.30, 0.39), 0.40, "below_break_even"),
    ],
)
def test_verdict_classification_edges(ci, be, label) -> None:
    assert classify(ci, be) == label
    assert classify(Interval(low=ci[0], high=ci[1]), be) == label


def test_verdict_reasons_include_setup_checks(walk) -> None:
    ctx = ctx_for(walk)
    checks = [
        CheckOut(id="trend_alignment", title="t", status="caution", message="BUY is against the trend on H4.", data={}),
        CheckOut(id="sl_distance", title="s", status="caution", message="SL is inside normal noise.", data={}),
        CheckOut(id="momentum", title="m", status="info", message="ignored", data={}),
    ]
    res = compute_odds(ctx, spec_for(ctx), checks, None)
    text = " ".join(res.verdict.reasons)
    assert "against the trend on H4" in text and "inside normal noise" in text
    assert "ignored" not in text
    assert "break-even" in res.verdict.reasons[0]
    assert all("will win" not in r and "probability of winning" not in r for r in res.verdict.reasons)


def test_too_few_similar_cases_shows_baseline_only() -> None:
    df = random_walk(700, seed=4)  # ~600 trials, few in any one trend state
    ctx = ctx_for(df, ocfg=replace(OCFG, min_conditional_trials=10_000))
    res = compute_odds(ctx, spec_for(ctx), [], None)
    assert res.conditional.available is False
    assert "Too few similar cases" in (res.conditional.reason or "") or res.conditional.trend_state == "unknown"
    assert res.verdict.basis == "baseline"


def test_conditional_used_only_when_validation_says_it_helps(walk) -> None:
    ctx = ctx_for(walk)
    spec = spec_for(ctx)
    res = compute_odds(ctx, spec, [], None)
    if not res.conditional.available:
        pytest.skip("current trend state unknown in this synthetic series")
    assert res.conditional.used_in_verdict is False and res.verdict.basis == "baseline"

    class Beats:
        conditional_beats_baseline = True

    res2 = compute_odds(ctx, spec, [], Beats())  # type: ignore[arg-type]
    assert res2.conditional.used_in_verdict and res2.verdict.basis == "conditional"


# -- validation ------------------------------------------------------------------------------------------


def test_validation_estimates_use_only_earlier_data(walk) -> None:
    bars = Bars.from_frame(walk)
    combos = build_combos(walk, bars, 48, DEFAULT_CONFIG, OCFG)
    cut = 4500
    altered = walk.copy()
    altered.loc[cut:, ["open", "high", "low", "close"]] *= 1.25
    combos2 = build_combos(altered, Bars.from_frame(altered), 48, DEFAULT_CONFIG, OCFG)
    split = int(len(walk) * 0.7)
    checked = 0
    for c, c2 in zip(combos, combos2, strict=True):
        for p in np.flatnonzero((c["idx"] >= split) & (c["idx"] < cut))[::50]:
            assert estimates_at(c, int(p), split, OCFG) == estimates_at(c2, int(p), split, OCFG)
            checked += 1
    assert checked > 100
    # ...and changing the past DOES change them (the test can fail).
    past = walk.copy()
    past.loc[100:2000, ["open", "high", "low", "close"]] *= 1.25
    combos3 = build_combos(past, Bars.from_frame(past), 48, DEFAULT_CONFIG, OCFG)
    p = int(np.flatnonzero(combos[0]["idx"] >= split)[0])
    assert estimates_at(combos[0], p, split, OCFG) != estimates_at(combos3[0], p, split, OCFG)


def test_validation_on_a_random_walk_is_calibrated(walk) -> None:
    r = validate(walk, "H1", 48, DEFAULT_CONFIG, OCFG)
    assert r is not None and r.test_setups > 1000
    assert r.calibration_error < 0.05  # pure noise: history should be roughly right
    assert sum(b.count for b in r.reliability) == r.test_setups
    assert r.scores["expanding"].brier < 0.25
    # No real trend information in a random walk: conditional must not "help".
    assert r.conditional_beats_baseline is False
    assert r.summary_line().startswith("Estimate check: predicted vs realised within")


def test_validation_needs_enough_history() -> None:
    assert validate(random_walk(400), "H1", 48, DEFAULT_CONFIG, OCFG) is None


def test_trend_states_on_walk_have_all_kinds(walk) -> None:
    s = trend_states(walk, DEFAULT_CONFIG)
    assert set(np.unique(s)) >= {-9, -1, 0, 1}
