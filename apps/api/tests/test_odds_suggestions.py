"""Phase C: suggestions engine. SYNTHETIC TEST FIXTURES only."""

from decimal import Decimal

import numpy as np
import pytest

from app.analysis.config import DEFAULT_CONFIG
from app.analysis.structure import Level
from app.odds.config import OddsConfig
from app.odds.engine import SignalSpec, build_context, compute_odds
from app.odds.models import Alternative, HitStats, Interval
from app.odds.replay import Bars, simulate
from app.odds.suggestions import (
    build_suggestions,
    decide,
    holdout_ev,
    is_meaningful,
    recommended_lot,
)
from tests.test_odds_engine import random_walk

OCFG = OddsConfig()


# -- equal-risk lot ----------------------------------------------------------------------------


def btc_spec(sl_distance: float = 1400.0) -> SignalSpec:
    return SignalSpec(
        direction=-1, order_type="SELL_STOP", entry=58000.0, stop_loss=58000.0 + sl_distance,
        take_profits=(), live_price=60000.0, lot=Decimal("0.5"), contract_size=Decimal(1),
    )


def test_btc_example_risk_and_equal_risk_lots() -> None:
    spec = btc_spec()
    assert spec.risk_usd == pytest.approx(700.0)  # 0.5 lot x 1,400 points x 1
    assert recommended_lot(spec, 2000.0) == Decimal("0.35")  # 700 / 2000
    assert recommended_lot(spec, 1500.0) == Decimal("0.46")  # 0.4666.. rounded DOWN
    assert recommended_lot(spec, 700.0) == Decimal("1.00")
    no_lot = SignalSpec(**{**btc_spec().__dict__, "lot": None})
    assert recommended_lot(no_lot, 1000.0) is None


# -- noise guard ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ev", "ci", "train", "test", "held", "meaningful"),
    [
        (0.30, (0.20, 0.40), 0.3, 0.3, True, True),  # clearly better everywhere
        (0.30, (0.05, 0.55), 0.3, 0.3, True, False),  # ranges overlap
        (0.30, (0.20, 0.40), 0.3, -0.2, False, False),  # failed on the hold-out part
        (0.30, (0.20, 0.40), -0.3, 0.3, False, False),  # would not have been chosen
        (-0.50, (-0.60, -0.40), 0.3, 0.3, True, False),  # worse on the full history
    ],
)
def test_meaningful_improvement_rule(ev, ci, train, test, held, meaningful) -> None:
    assert is_meaningful(ev, ci, 0.0, (-0.1, 0.1), train, test, 0.0, 0.0) == (held, meaningful)


def test_holdout_halves_share_no_data() -> None:
    df = random_walk(4000, seed=9)
    bars = Bars.from_frame(df)
    o = simulate(bars, +1, 1.0, [2.0], 48)[0]
    split = 2800
    altered = df.copy()
    altered.loc[split:, ["open", "high", "low", "close"]] *= 1.2
    o2 = simulate(Bars.from_frame(altered), +1, 1.0, [2.0], 48)[0]
    # The earlier half is untouched by anything at or after the split.
    assert holdout_ev(o, split, 1.96)[0] == holdout_ev(o2, split, 1.96)[0]
    assert (o.end_index[o.end_index < split] < split).all()


# -- recommended action ----------------------------------------------------------------------------------


def alt(kind="sl", verdict="above_break_even", ev=0.2, meaningful=False, entry=100.0,
        label="x", lot=None) -> Alternative:
    stats = HitStats(
        n=1000, n_eff=50, hits=500, hit_rate=0.5, hit_ci=Interval(low=0.4, high=0.6), loss_rate=0.5,
        timeout_rate=0.0, break_even=0.33, reward_risk=2.0, ev_r=ev, ev_r_ci=None, ev_usd=None,
        timeout_mean_r=None, ev_from_tp=None, ev_from_sl=None, ev_from_timeout=None,
        median_bars=5, median_bars_to_hit=5, ambiguous_share=0, mean_mfe_r=1, mean_mae_r=1, too_few=False,
    )
    return Alternative(
        kind=kind, label=label, description=f"{label} description", order_type="MARKET", entry=entry,
        stop_loss=90.0, target=120.0, sl_distance_atr=1.0, stats=stats, p_triggered=None,
        p_triggered_ci=None, ev_r=ev, ev_r_ci=None, ev_usd_equal_risk=None, risk_usd_at_signal_lot=None,
        recommended_lot=lot, delta_ev_r=None, delta_hit_rate=None, train_ev_r=None, test_ev_r=None,
        held_out=meaningful, meaningful=meaningful, verdict=verdict,
    )


def test_action_take_as_given() -> None:
    r = decide([alt("original"), alt(ev=0.25)], 0.0)
    assert r.action == "take_as_given" and r.action_label == "Take as given"
    assert any("No tested alternative" in x for x in r.reasons)
    assert r.disclaimer == "Based on historical hit rates, not a prediction."


def test_action_take_with_changes_lists_the_sl_change() -> None:
    r = decide([alt("original", ev=0.05), alt("sl", ev=0.4, meaningful=True, label="SL 2 ATR", lot=0.35)], 0.0)
    assert r.action == "take_with_changes"
    assert r.changes == ["SL 2 ATR description (lot 0.35 keeps the same $ risk)"]


def test_action_wait_for_better_entry_names_the_level() -> None:
    r = decide([alt("original", ev=0.05), alt("entry", ev=0.5, meaningful=True, entry=95.5, label="Wait for EMA50")], 0.0)
    assert r.action == "wait_for_better_entry" and r.level == 95.5
    assert r.changes == ["Wait for EMA50 description"]


def test_action_skip_when_nothing_is_above_break_even() -> None:
    r = decide([
        alt("original", verdict="below_break_even", ev=-0.3),
        alt("sl", verdict="near_break_even", ev=-0.05),
        alt("entry", verdict="below_break_even", ev=-0.2),
    ], 0.0)
    assert r.action == "skip" and r.action_label == "Skip"


def test_near_break_even_says_no_measurable_edge() -> None:
    r = decide([alt("original", verdict="near_break_even", ev=0.1), alt("sl", verdict="below_break_even", ev=-0.2)], 0.0)
    assert r.action == "no_measurable_edge"
    assert r.action_label == "No measurable edge either way"
    assert any("includes break-even" in x for x in r.reasons)
    assert r.disclaimer == "Based on historical hit rates, not a prediction."


def test_skip_is_not_used_when_a_candidate_has_a_clearly_positive_ev() -> None:
    """Hit rates below break-even, but one alternative's EV range is entirely above zero
    (many trades still open at the horizon in profit): not "Skip"."""
    o = alt("original", verdict="below_break_even", ev=0.07)
    o.ev_r_ci = Interval(low=-0.06, high=0.2)
    good = alt("sl", verdict="below_break_even", ev=0.3, label="SL 1 ATR")
    good.ev_r_ci = Interval(low=0.07, high=0.5)
    r = decide([o, good], 0.0)
    assert r.action == "no_measurable_edge"
    assert any("clearly above zero (SL 1 ATR)" in x for x in r.reasons)
    # Without that alternative it is a Skip, and the reason does not claim anything false.
    r2 = decide([o, alt("sl", verdict="below_break_even", ev=-0.1)], 0.0)
    assert r2.action == "skip"
    assert any("none had an average result clearly above zero" in x for x in r2.reasons)


def test_take_as_given_only_when_above_break_even() -> None:
    for verdict, ev in (("near_break_even", 0.9), ("below_break_even", 0.5), ("not_available", 0.3)):
        r = decide([alt("original", verdict=verdict, ev=ev)], 0.0)
        assert r.action != "take_as_given", verdict
    assert decide([alt("original", verdict="above_break_even", ev=0.1)], 0.0).action == "take_as_given"


def test_edge_reason_mentions_an_ev_range_that_includes_zero() -> None:
    a = alt("original", verdict="near_break_even", ev=0.08)
    a.stats.ev_r_ci = Interval(low=-0.1, high=0.25)
    r = decide([a], 0.0)
    assert any("includes zero" in x for x in r.reasons)


def test_meaningful_entry_beats_meaningful_sl_when_its_ev_is_higher() -> None:
    r = decide([alt("original", ev=0.0), alt("sl", ev=0.3, meaningful=True),
                alt("entry", ev=0.6, meaningful=True, entry=97.0)], 0.0)
    assert r.action == "wait_for_better_entry"


# -- end to end on a synthetic series -------------------------------------------------------------------------


def test_build_suggestions_end_to_end() -> None:
    df = random_walk(6000, seed=5)
    live = float(df["close"].iloc[-1])
    ctx = build_context(df, "H1", 48, DEFAULT_CONFIG, OCFG, [Level(live - 25, 4, 0, 0)])
    spec = SignalSpec(
        direction=+1, order_type="MARKET", entry=live, stop_loss=live - 0.6 * ctx.atr_now,
        take_profits=(live + 2 * ctx.atr_now,), live_price=live, lot=Decimal("0.1"),
        contract_size=Decimal(100),
    )
    odds = compute_odds(ctx, spec, [], None)
    rep = build_suggestions(ctx, spec, odds)
    kinds = [a.kind for a in rep.alternatives]
    assert kinds[0] == "original"
    assert "sl" in kinds
    assert rep.action in ("take_as_given", "take_with_changes", "wait_for_better_entry", "skip")
    o = rep.alternatives[0]
    assert o.ev_r == pytest.approx(odds.baseline.ev_r, abs=1e-9)  # same replay, same data
    for a in rep.alternatives[1:]:
        assert a.target == pytest.approx(o.target)  # target price kept fixed
        if a.recommended_lot is not None:
            sl_dist = abs(a.entry - a.stop_loss)
            # never more $ risk (prices in the output are rounded to 4 decimals)
            assert a.recommended_lot * sl_dist * 100 <= spec.risk_usd * 1.001
        assert a.note in ("No clear difference.", "Meaningful improvement (held out-of-sample).")
    # Pure noise: nothing should pass the noise guard.
    assert not any(a.meaningful for a in rep.alternatives)
    assert np.isfinite(o.stats.n_eff)


def test_no_duplicate_reasons() -> None:
    o = alt("original", verdict="below_break_even", ev=0.07)
    o.ev_r_ci = Interval(low=-0.06, high=0.2)
    good = alt("sl", verdict="below_break_even", ev=0.3, label="SL 1 ATR")
    good.ev_r_ci = Interval(low=0.07, high=0.5)
    reasons = decide([o, good], 0.0).reasons
    assert sum("out-of-sample improvement" in r for r in reasons) == 1
