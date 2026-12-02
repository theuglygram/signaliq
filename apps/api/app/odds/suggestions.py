"""Step 5 suggestions: what concrete changes did better historically?

Alternatives are replayed through the SAME engine (same data, horizon, trigger window):
- SL alternatives: just beyond the nearest confirmed swing on the adverse side
  (+ `sl_swing_buffer_atr`), and fixed 1.0 / 1.5 / 2.0 ATR. The target PRICE is kept.
- Entry alternatives: a pending LIMIT at the nearest support/resistance level or EMA20 /
  EMA50 on the favourable side (a pullback), keeping the same SL distance and the same
  target price. A limit that never fills counts as 0 R for that signal opportunity.

Comparisons use EV in R PER SIGNAL OPPORTUNITY, because alternatives change the payoff
(a wider SL hits more often but wins less per R), so hit rates alone are not comparable.

NOISE GUARD. An alternative is a "meaningful improvement" only if
  1. its EV interval does not overlap the original's (full history), AND
  2. it held up out of sample: it beat the original on the first `holdout_split` of
     history (where it would have been chosen) AND on the remaining part.
Otherwise: "no clear difference".

Equal risk: recommended lot = original risk in $ / (new SL distance x contract size),
rounded down to 0.01 lot, so the dollar risk never exceeds the signal's.
"""

import math
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

import numpy as np

from app.odds.engine import (
    Context,
    OddsResult,
    OddsUnavailable,
    SignalSpec,
    Target,
    _f,
    classify,
    hit_stats,
    interval,
    reference_target,
    replay,
)
from app.odds.models import Alternative, SuggestionsReport, VerdictLabel
from app.odds.replay import OrderType, Outcomes
from app.odds.stats import mean_interval, overlaps
from app.odds.summary import summarize, summarize_pending

ACTION_LABELS = {
    "take_as_given": "Take as given",
    "take_with_changes": "Take with changes",
    "wait_for_better_entry": "Wait for a better entry",
    "no_measurable_edge": "No measurable edge either way",
    "skip": "Skip",
}
LOT_STEP = Decimal("0.01")


@dataclass
class Candidate:
    kind: str
    label: str
    description: str
    order_type: OrderType
    entry: float
    stop_loss: float


def _ev_stats(o: Outcomes, mask: np.ndarray | None, z: float) -> tuple[float, tuple[float, float]]:
    """EV in R per signal opportunity (non-triggered = 0) and its interval."""
    keep = np.ones(len(o), dtype=bool) if mask is None else mask
    r = o.r[keep]
    if len(r) == 0:
        return math.nan, (-math.inf, math.inf)
    span = (o.wait + o.bars)[keep]
    n_eff = len(r) / max(1.0, float(span.mean()))
    m = float(r.mean())
    return m, mean_interval(m, float(r.std()), n_eff, z)


def holdout_ev(o: Outcomes, split: int, z: float) -> tuple[float, float]:
    """EV per opportunity on the earlier part (trials whose data ENDS before the split)
    and on the later part (trials that START at or after it): no shared bars."""
    train, _ = _ev_stats(o, o.end_index < split, z)
    test, _ = _ev_stats(o, o.index >= split, z)
    return train, test


def is_meaningful(
    ev: float,
    ci: tuple[float, float],
    orig_ev: float,
    orig_ci: tuple[float, float],
    train: float,
    test: float,
    orig_train: float,
    orig_test: float,
) -> tuple[bool, bool]:
    """(held_out, meaningful). Held out = better on the earlier part (where it would be
    chosen) AND on the later part. Meaningful = better, ranges don't overlap, held out."""
    held = bool(train > orig_train and test > orig_test)
    return held, bool(ev > orig_ev and not overlaps(ci, orig_ci) and held)


def recommended_lot(spec: SignalSpec, new_sl_distance: float) -> Decimal | None:
    risk = spec.risk_usd
    if risk is None or new_sl_distance <= 0:
        return None
    lot = Decimal(str(risk)) / (Decimal(str(new_sl_distance)) * spec.contract_size)
    return lot.quantize(LOT_STEP, rounding=ROUND_DOWN)


def _candidates(ctx: Context, spec: SignalSpec, target: Target) -> list[Candidate]:
    d, e, a = spec.direction, spec.entry, ctx.atr_now
    out: list[Candidate] = []
    cfg = ctx.ocfg

    def sl_ok(sl: float) -> bool:
        dist = (e - sl) * d
        return dist > 0 and abs(dist - spec.sl_distance) > 0.05 * a and (target.price - e) * d > 0

    # Swing beyond the entry on the adverse side, confirmed by the last bar.
    recent = len(ctx.bars) - ctx.acfg.level_lookback_candles
    kind = "low" if d > 0 else "high"
    swings = [
        p for p in ctx.pivots
        if p.kind == kind and p.index >= recent and (e - p.price) * d > 0
    ]
    if swings:
        nearest = min(swings, key=lambda p: abs(e - p.price))
        sl = nearest.price - d * cfg.sl_swing_buffer_atr * a
        if sl_ok(sl):
            side = "below the swing low" if d > 0 else "above the swing high"
            out.append(Candidate(
                "sl", f"SL {side}",
                f"SL {cfg.sl_swing_buffer_atr:g} ATR {side} at {nearest.price:,.{spec.decimals}f}",
                spec.order_type, e, sl,
            ))
    for k in cfg.sl_fixed_atr:
        sl = e - d * k * a
        if sl_ok(sl):
            out.append(Candidate("sl", f"SL {k:g} ATR", f"SL fixed at {k:g} ATR from the entry",
                                 spec.order_type, e, sl))

    # Pullback entries: limit orders on the favourable side of the live price.
    live = spec.live_price
    limit: OrderType = "BUY_LIMIT" if d > 0 else "SELL_LIMIT"
    pulls: list[tuple[str, float]] = []
    for lv in ctx.levels:
        pulls.append((f"{'support' if d > 0 else 'resistance'} ({lv.touches} touches)", lv.price))
    pulls += [(f"EMA{ctx.acfg.ema_fast}", ctx.ema_fast), (f"EMA{ctx.acfg.ema_mid}", ctx.ema_mid)]
    seen: list[float] = []
    for name, level in sorted(pulls, key=lambda x: abs(live - x[1])):
        dist = (live - level) * d  # > 0: level is on the pullback side
        if not (0.25 * a <= dist <= cfg.max_pullback_atr * a):
            continue
        if any(abs(level - s) < 0.25 * a for s in seen):
            continue
        new_sl = level - d * spec.sl_distance
        if (target.price - level) * d <= 0:
            continue
        seen.append(level)
        out.append(Candidate(
            "entry", f"Wait for {name} at {level:,.{spec.decimals}f}",
            f"Limit {('buy' if d > 0 else 'sell')} at {name} {level:,.{spec.decimals}f}, same SL "
            "distance, same target",
            limit, level, new_sl,
        ))
        if len([c for c in out if c.kind == "entry"]) >= 3:
            break
    return out


def _evaluate(ctx: Context, spec: SignalSpec, c: Candidate, target: Target) -> Outcomes:
    return replay(
        ctx, spec, c.order_type, c.entry, abs(c.entry - c.stop_loss), [abs(target.price - c.entry)]
    )[0]


def build_suggestions(ctx: Context, spec: SignalSpec, odds: OddsResult) -> SuggestionsReport:
    cfg = ctx.ocfg
    target = reference_target(ctx, spec)
    split = ctx.split_index
    risk = spec.risk_usd

    orig_o = odds.reference_outcomes
    o_ev, o_ci = _ev_stats(orig_o, None, cfg.z)
    o_train, o_test = holdout_ev(orig_o, split, cfg.z)

    def make(c: Candidate, o: Outcomes, is_original: bool) -> Alternative:
        s = summarize(o, cfg)
        pending = c.order_type != "MARKET"
        ps = summarize_pending(o, cfg) if pending else None
        ev, ci = _ev_stats(o, None, cfg.z)
        tr, te = holdout_ev(o, split, cfg.z)
        sl_dist = abs(c.entry - c.stop_loss)
        lot = None if is_original else recommended_lot(spec, sl_dist)
        if is_original:
            held, meaningful = None, False
        else:
            held, meaningful = is_meaningful(ev, ci, o_ev, o_ci, tr, te, o_train, o_test)
        verdict: VerdictLabel = "not_available" if s.too_few else classify(s.hit_ci, s.break_even)
        return Alternative(
            kind="original" if is_original else c.kind,  # type: ignore[arg-type]
            label=c.label,
            description=c.description,
            order_type=c.order_type,
            entry=round(c.entry, spec.decimals + 2),
            stop_loss=round(c.stop_loss, spec.decimals + 2),
            target=round(target.price, spec.decimals + 2),
            sl_distance_atr=round(sl_dist / ctx.atr_now, 3),
            stats=hit_stats(s, spec.usd(sl_dist)),
            p_triggered=_f(ps.p_triggered) if ps else None,
            p_triggered_ci=interval(ps.p_triggered_ci) if ps else None,
            ev_r=_f(ev),
            ev_r_ci=None if math.isinf(ci[0]) else interval(ci),
            ev_usd_equal_risk=None if risk is None or math.isnan(ev) else round(ev * risk, 2),
            risk_usd_at_signal_lot=None if spec.usd(sl_dist) is None else round(spec.usd(sl_dist), 2),
            recommended_lot=None if lot is None else float(lot),
            delta_ev_r=None if is_original or math.isnan(ev) else round(ev - o_ev, 4),
            delta_hit_rate=(
                None if is_original or s.n == 0 or odds.baseline_raw.n == 0
                else round(s.hit_rate - odds.baseline_raw.hit_rate, 4)
            ),
            train_ev_r=_f(tr),
            test_ev_r=_f(te),
            held_out=held,
            meaningful=meaningful,
            verdict=verdict,
            note=None if is_original else (
                "Meaningful improvement (held out-of-sample)." if meaningful
                else "No clear difference."
            ),
        )

    original = Candidate("original", "As given", "The signal as given, judged at "
                         f"{target.label}", spec.order_type, spec.entry, spec.stop_loss)
    alts = [make(original, orig_o, True)]
    for c in _candidates(ctx, spec, target):
        try:
            alts.append(make(c, _evaluate(ctx, spec, c, target), False))
        except (OddsUnavailable, ValueError):
            continue  # e.g. spread wider than this alternative's stop
    return decide(alts, cfg.poor_ev_r, split_at=int(ctx.bars.open_time[split]))


def decide(alts: list[Alternative], poor_ev_r: float, split_at: int | None = None) -> SuggestionsReport:
    """Rule-based recommended action (see module doc)."""
    from app.market.router import iso

    original = alts[0]
    better = sorted((a for a in alts[1:] if a.meaningful), key=lambda a: -(a.ev_r or 0))
    reasons: list[str] = []
    changes: list[str] = []
    level = None

    def bad(a: Alternative) -> bool:
        # Break-even ignores trades still open at the horizon, so a candidate whose EV range
        # is entirely above zero is never "bad", whatever its hit rate.
        if a.ev_r_ci is not None and a.ev_r_ci.low > 0:
            return False
        if a.verdict == "below_break_even":
            return True
        return a.verdict in ("near_break_even", "not_available") and (a.ev_r is None or a.ev_r <= poor_ev_r)

    o_desc = (
        f"As given: hit rate {_p(original.stats.hit_rate)} (range {_p(original.stats.hit_ci.low)}-"
        f"{_p(original.stats.hit_ci.high)}) vs break-even {_p(original.stats.break_even)}, "
        f"average {_r(original.ev_r)} per signal."
    )
    if better:
        best = better[0]
        if best.kind == "entry":
            action = "wait_for_better_entry"
            level = best.entry
            changes.append(best.description)
        else:
            action = "take_with_changes"
            changes += [
                f"{a.description}" + (f" (lot {a.recommended_lot:g} keeps the same $ risk)"
                                       if a.recommended_lot is not None else "")
                for a in better if a.kind == "sl"
            ][:1]
        reasons.append(o_desc)
        reasons.append(
            f"{best.label}: average {_r(best.ev_r)} per signal vs {_r(original.ev_r)}, a "
            "difference outside both ranges, and it was better on both the earlier and the "
            "later part of history."
        )
    elif original.verdict == "above_break_even":
        action = "take_as_given"
        reasons.append(o_desc)
        reasons.append("The 95% range of the hit rate is above break-even.")
        if len(alts) > 1:
            reasons.append("No tested alternative was a clear, out-of-sample improvement.")
    elif all(bad(a) for a in alts):
        action = "skip"
        reasons.append(o_desc)
        reasons.append(
            "Neither the signal nor any tested alternative had a hit rate clearly above "
            "break-even, and none had an average result clearly above zero."
        )
    else:
        action = "no_measurable_edge"
        reasons.append(o_desc)
        reasons.append(_edge_reason(original))
        positive = [a for a in alts[1:] if a.ev_r_ci is not None and a.ev_r_ci.low > 0]
        if positive:
            names = ", ".join(a.label for a in positive[:3])
            reasons.append(
                f"Some alternatives had an average result clearly above zero ({names}), but "
                "none was a clear, out-of-sample improvement on the signal."
            )
        elif len(alts) > 1:
            reasons.append("No tested alternative was a clear, out-of-sample improvement.")
    return SuggestionsReport(
        available=True,
        action=action,  # type: ignore[arg-type]
        action_label=ACTION_LABELS[action],
        level=level,
        changes=changes,
        reasons=reasons,
        holdout_split_at=iso(split_at) if split_at is not None else None,
        alternatives=alts,
    )


def _edge_reason(a: Alternative) -> str:
    s = a.stats
    if a.verdict == "below_break_even":
        head = "The hit rate's 95% range is below break-even"
    else:
        head = "The hit rate's 95% range includes break-even"
    tail = ""
    if s.ev_r is not None and s.ev_r_ci is not None:
        tail = (
            f"; the average result {s.ev_r:+.2f}R per trade has a range of "
            f"{s.ev_r_ci.low:+.2f}R to {s.ev_r_ci.high:+.2f}R"
        )
        if s.ev_r_ci.low <= 0 <= s.ev_r_ci.high:
            tail += ", which includes zero"
    return f"{head}{tail}. History does not separate this setup from a coin-flip at these odds."


def _p(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.0f}%"


def _r(x: float | None) -> str:
    return "n/a" if x is None else f"{x:+.2f}R"
