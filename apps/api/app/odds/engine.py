"""Step 5 odds for one resolved signal: baseline, trend-conditional, pending-order figures,
exit-level table and a rule-based verdict. Pure (no I/O): candles come from the caller.

Wording rule: every figure is a "historical hit rate of similar setups", never a
prediction, and always comes with n, n_eff and a 95% range.
"""

import math
from dataclasses import dataclass, field
from decimal import Decimal

import numpy as np
import pandas as pd

from app.analysis.config import AnalysisConfig
from app.analysis.models import CheckOut
from app.analysis.structure import Level, Pivot, find_pivots
from app.odds.config import OddsConfig
from app.odds.models import (
    ConditionalOut,
    ExitLevel,
    HitStats,
    Interval,
    PendingOut,
    ValidationRef,
    Verdict,
    VerdictLabel,
)
from app.odds.replay import (
    NO_TREND,
    Bars,
    OrderType,
    Outcomes,
    order_side,
    relative_state,
    simulate,
    trend_states,
)
from app.odds.summary import PendingStats, RateStats, summarize, summarize_pending
from app.odds.validation import ValidationResult


class OddsUnavailable(Exception):
    """The odds cannot be computed for this signal (reason shown to the user)."""


@dataclass(frozen=True)
class SignalSpec:
    direction: int  # +1 buy, -1 sell
    order_type: OrderType
    entry: float
    stop_loss: float
    take_profits: tuple[float, ...]
    live_price: float
    lot: Decimal | None
    contract_size: Decimal
    spread: float = 0.0
    decimals: int = 2

    @property
    def sl_distance(self) -> float:
        return abs(self.entry - self.stop_loss)

    def usd(self, distance: float, lot: Decimal | None = None) -> float | None:
        lot = self.lot if lot is None else lot
        if lot is None:
            return None
        return float(Decimal(str(distance)) * lot * self.contract_size)

    @property
    def risk_usd(self) -> float | None:
        return self.usd(self.sl_distance)


@dataclass
class Context:
    """Everything replays need, prepared once per analysis."""

    df: pd.DataFrame
    bars: Bars
    states: np.ndarray
    pivots: list[Pivot]
    timeframe: str
    horizon: int
    trigger_window: int
    atr_now: float
    ema_fast: float
    ema_mid: float
    acfg: AnalysisConfig
    ocfg: OddsConfig
    levels: list[Level] = field(default_factory=list)

    @property
    def split_index(self) -> int:
        return int(len(self.bars) * self.ocfg.holdout_split)


def build_context(
    df: pd.DataFrame,
    timeframe: str,
    horizon: int,
    acfg: AnalysisConfig,
    ocfg: OddsConfig,
    levels: list[Level],
) -> Context:
    from app.analysis.indicators import ema

    df = df.reset_index(drop=True)
    bars = Bars.from_frame(df, ocfg.atr_period)
    atr_now = float(bars.atr[-1]) if len(bars) else math.nan
    if not (atr_now > 0):
        raise OddsUnavailable("Not enough candles to compute the ATR on this timeframe.")
    return Context(
        df=df,
        bars=bars,
        states=trend_states(df, acfg),
        pivots=find_pivots(df, acfg.pivot_window),
        timeframe=timeframe,
        horizon=horizon,
        trigger_window=ocfg.trigger_window_bars[timeframe],
        atr_now=atr_now,
        ema_fast=float(ema(df["close"], acfg.ema_fast).iloc[-1]),
        ema_mid=float(ema(df["close"], acfg.ema_mid).iloc[-1]),
        acfg=acfg,
        ocfg=ocfg,
        levels=levels,
    )


# -- replay helpers ---------------------------------------------------------------------------


def entry_distance_atr(ctx: Context, order_type: OrderType, entry: float, live: float) -> float:
    side = order_side(order_type)
    if side == 0:
        return 0.0
    d = (entry - live) * side
    if d <= 0:
        raise OddsUnavailable(
            f"The {order_type.replace('_', ' ')} order is on the wrong side of the live price, "
            "so there is no history of similar orders to replay (see the order check)."
        )
    return d / ctx.atr_now


def replay(
    ctx: Context,
    spec: SignalSpec,
    order_type: OrderType,
    entry: float,
    sl_distance: float,
    target_distances: list[float],
) -> list[Outcomes]:
    return simulate(
        ctx.bars,
        spec.direction,
        sl_distance / ctx.atr_now,
        [d / ctx.atr_now for d in target_distances],
        ctx.horizon,
        order_type=order_type,
        entry_atr=entry_distance_atr(ctx, order_type, entry, spec.live_price),
        trigger_window=ctx.trigger_window,
        spread_atr=spec.spread / ctx.atr_now,
        stop_fill_policy=ctx.ocfg.stop_fill_bar_policy,
    )


def interval(t: tuple[float, float]) -> Interval:
    return Interval(low=float(t[0]), high=float(t[1]))


def _f(x: float) -> float | None:
    return None if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else float(x)


def hit_stats(s: RateStats, risk_usd: float | None) -> HitStats:
    ev_ci = None if math.isinf(s.ev_ci[0]) else interval(s.ev_ci)
    return HitStats(
        n=s.n,
        n_eff=round(s.n_eff, 1),
        hits=s.hits,
        hit_rate=_f(s.hit_rate),
        hit_ci=interval(s.hit_ci),
        loss_rate=_f(s.loss_rate),
        timeout_rate=_f(s.timeout_rate),
        break_even=s.break_even,
        reward_risk=s.reward_risk,
        ev_r=_f(s.ev_r),
        ev_r_ci=ev_ci,
        timeout_mean_r=_f(s.timeout_mean_r),
        ev_from_tp=_f(s.ev_from_tp),
        ev_from_sl=_f(s.ev_from_sl),
        ev_from_timeout=_f(s.ev_from_timeout),
        ev_usd=(None if risk_usd is None or _f(s.ev_r) is None else round(s.ev_r * risk_usd, 2)),
        median_bars=_f(s.median_bars),
        median_bars_to_hit=_f(s.median_bars_to_hit),
        ambiguous_share=_f(s.ambiguous_share),
        mean_mfe_r=_f(s.mean_mfe_r),
        mean_mae_r=_f(s.mean_mae_r),
        too_few=s.too_few,
    )


def classify(ci: tuple[float, float] | Interval, break_even: float) -> VerdictLabel:
    """Above / near / below break-even from the 95% range (edges count as 'near')."""
    low, high = (ci.low, ci.high) if isinstance(ci, Interval) else ci
    if low > break_even:
        return "above_break_even"
    if high < break_even:
        return "below_break_even"
    return "near_break_even"


def not_distinguishable(ci: Interval, break_even: float) -> bool:
    return ci.low <= break_even <= ci.high


# -- targets -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    label: str
    kind: str
    price: float


def exit_targets(ctx: Context, spec: SignalSpec) -> list[Target]:
    d, e, sl = spec.direction, spec.entry, spec.sl_distance
    out: list[Target] = []
    for k, tp in enumerate(spec.take_profits, 1):
        if (tp - e) * d > 0:
            out.append(Target(f"TP{k}", "tp", tp))
    for r in ctx.ocfg.exit_r_multiples:
        out.append(Target(f"{r:g}R", "r", e + d * r * sl))
    for a in ctx.ocfg.exit_atr_multiples:
        out.append(Target(f"{a:g} ATR", "atr", e + d * a * ctx.atr_now))
    beyond = sorted(
        (lv for lv in ctx.levels if (lv.price - e) * d > 0), key=lambda lv: abs(lv.price - e)
    )[: ctx.ocfg.exit_sr_levels]
    for lv in beyond:
        name = "Resistance" if d > 0 else "Support"
        out.append(Target(f"{name} ({lv.touches} touches)", "level", lv.price))
    return out


def reference_target(ctx: Context, spec: SignalSpec) -> Target:
    for k, tp in enumerate(spec.take_profits, 1):
        if (tp - spec.entry) * spec.direction > 0:
            return Target(f"TP{k}", "tp", tp)
    r = ctx.ocfg.verdict_reference_r
    return Target(f"{r:g}R", "r", spec.entry + spec.direction * r * spec.sl_distance)


# -- odds ---------------------------------------------------------------------------------------------


@dataclass
class OddsResult:
    reference: ExitLevel
    baseline: HitStats
    baseline_raw: RateStats
    reference_outcomes: Outcomes
    conditional: ConditionalOut
    pending: PendingOut | None
    pending_raw: PendingStats | None
    exit_levels: list[ExitLevel]
    verdict: Verdict


def compute_odds(
    ctx: Context,
    spec: SignalSpec,
    checks: list[CheckOut],
    validation: ValidationResult | None,
) -> OddsResult:
    if (spec.entry - spec.stop_loss) * spec.direction <= 0:
        raise OddsUnavailable("The stop-loss is on the wrong side of the entry.")
    targets = exit_targets(ctx, spec)
    ref = reference_target(ctx, spec)
    if all(t.price != ref.price for t in targets):
        targets.insert(0, ref)
    dists = [abs(t.price - spec.entry) for t in targets]
    outcomes = replay(ctx, spec, spec.order_type, spec.entry, spec.sl_distance, dists)
    risk = spec.risk_usd
    pending = spec.order_type != "MARKET"

    levels: list[ExitLevel] = []
    for t, dist, o in zip(targets, dists, outcomes, strict=True):
        s = summarize(o, ctx.ocfg)
        hs = hit_stats(s, risk)
        levels.append(
            ExitLevel(
                label=t.label,
                kind=t.kind,  # type: ignore[arg-type]
                price=round(t.price, spec.decimals + 2),
                distance=round(dist, spec.decimals + 2),
                distance_atr=round(dist / ctx.atr_now, 3),
                reward_risk=round(dist / spec.sl_distance, 3),
                profit_usd=_round(spec.usd(dist)),
                stats=hs,
                not_distinguishable=not_distinguishable(hs.hit_ci, hs.break_even),
            )
        )
    ranked = [lv for lv in levels if lv.stats.ev_r is not None and not lv.stats.too_few]
    if ranked:
        max(ranked, key=lambda lv: lv.stats.ev_r).best_ev = True  # type: ignore[arg-type]

    ref_i = next(i for i, t in enumerate(targets) if t.price == ref.price)
    ref_o = outcomes[ref_i]
    base_raw = summarize(ref_o, ctx.ocfg)
    baseline = levels[ref_i].stats

    # Trend-conditional: trials whose trend state (relative to the direction) matches now.
    now_state = int(ctx.states[-1])
    rel_now = relative_state(now_state, spec.direction)
    trial_states = ctx.states[ref_o.index]
    if now_state == NO_TREND:
        conditional = ConditionalOut(
            available=False, trend_state=rel_now, trend_timeframe=ctx.timeframe,
            matching_trials=0, reason="The current trend state can't be classified (too little data).",
        )
    else:
        mask = trial_states == now_state
        cs = summarize(ref_o, ctx.ocfg, mask)
        if cs.n < ctx.ocfg.min_conditional_trials:
            conditional = ConditionalOut(
                available=False, trend_state=rel_now, trend_timeframe=ctx.timeframe,
                matching_trials=cs.n,
                reason=(
                    f"Too few similar cases: only {cs.n} past trades had the same trend state "
                    f"({rel_now}); at least {ctx.ocfg.min_conditional_trials} are needed. "
                    "Showing the baseline only."
                ),
            )
        else:
            beats = bool(validation and validation.conditional_beats_baseline)
            conditional = ConditionalOut(
                available=True, trend_state=rel_now, trend_timeframe=ctx.timeframe,
                matching_trials=cs.n, stats=hit_stats(cs, risk), used_in_verdict=beats,
                reason=None if beats else (
                    "Trend context adds no measurable information here (walk-forward "
                    "validation), so the verdict relies on the baseline."
                    if validation else "Not validated, so the verdict relies on the baseline."
                ),
            )

    pending_out = pending_raw = None
    if pending:
        pending_raw = summarize_pending(ref_o, ctx.ocfg)
        pending_out = PendingOut(
            order_type=spec.order_type,
            entry_distance_atr=round(
                entry_distance_atr(ctx, spec.order_type, spec.entry, spec.live_price), 3
            ),
            trigger_window_bars=ctx.trigger_window,
            n_opportunities=pending_raw.n_opportunities,
            n_eff=round(pending_raw.n_eff, 1),
            n_triggered=pending_raw.n_triggered,
            p_triggered=_f(pending_raw.p_triggered),
            p_triggered_ci=interval(pending_raw.p_triggered_ci),
            combined_hit_rate=_f(pending_raw.combined_hit_rate),
            combined_hit_ci=interval(pending_raw.combined_hit_ci),
            combined_ev_r=_f(pending_raw.combined_ev_r),
            combined_ev_usd=(
                None if risk is None or _f(pending_raw.combined_ev_r) is None
                else round(pending_raw.combined_ev_r * risk, 2)
            ),
        )

    verdict = build_verdict(ctx, spec, levels[ref_i], conditional, pending_out, checks, validation)
    return OddsResult(
        reference=levels[ref_i],
        baseline=baseline,
        baseline_raw=base_raw,
        reference_outcomes=ref_o,
        conditional=conditional,
        pending=pending_out,
        pending_raw=pending_raw,
        exit_levels=levels,
        verdict=verdict,
    )


def _round(x: float | None) -> float | None:
    return None if x is None else round(x, 2)


def pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.0f}%"


def build_verdict(
    ctx: Context,
    spec: SignalSpec,
    ref: ExitLevel,
    conditional: ConditionalOut,
    pending: PendingOut | None,
    checks: list[CheckOut],
    validation: ValidationResult | None,
) -> Verdict:
    s = ref.stats
    if s.too_few or s.hit_rate is None:
        return Verdict(
            label="not_available", basis="none", reference=ref.label,
            reasons=[f"Too few similar cases ({s.n}) to judge this setup."],
        )
    use_cond = conditional.used_in_verdict and conditional.stats is not None
    basis = conditional.stats if use_cond else s
    assert basis is not None
    label = classify(basis.hit_ci, basis.break_even)
    word = {"above_break_even": "above", "near_break_even": "not distinguishable from",
            "below_break_even": "below"}[label]
    which = f"in the current trend state ({conditional.trend_state})" if use_cond else "overall"
    reasons = [
        (f"At {ref.label} ({ref.reward_risk:.2f}R) similar setups {which} reached the target "
        f"before the stop {pct(basis.hit_rate)} of the time (95% range "
        f"{pct(basis.hit_ci.low)}-{pct(basis.hit_ci.high)}, n={basis.n:,}, "
        f"n_eff~{basis.n_eff:,.0f}). Break-even is {pct(basis.break_even)}: {word} break-even."),
    ]
    if basis.ev_r is not None:
        usd = f" (${basis.ev_usd:,.2f} at your lot)" if basis.ev_usd is not None else ""
        reasons.append(f"Average result per trade: {basis.ev_r:+.2f}R{usd}.")
    if conditional.reason:
        reasons.append(conditional.reason)
    elif use_cond and conditional.stats:
        reasons.append(
            f"Trend context helped out of sample, so the {conditional.trend_state}-trend "
            f"subset ({conditional.matching_trials:,} cases) is used."
        )
    if pending and pending.p_triggered is not None:
        reasons.append(
            f"The order filled in {pct(pending.p_triggered)} of similar situations within "
            f"{pending.trigger_window_bars} bars; per signal (unfilled = 0R) the average is "
            f"{(pending.combined_ev_r or 0):+.2f}R."
        )
    if (s.timeout_rate or 0) > 0.3:
        reasons.append(
            f"{pct(s.timeout_rate)} of similar trades were still open after {ctx.horizon} bars "
            "(closed at that bar's price)."
        )
    if (s.ambiguous_share or 0) > 0.05:
        reasons.append(
            f"{pct(s.ambiguous_share)} of trades hit stop and target in the same bar; these "
            "count as losses (conservative)."
        )
    by_id = {c.id: c for c in checks}
    for cid, prefix in (
        ("trend_alignment", "Trend"),
        ("sl_distance", "Stop-loss"),
        ("sl_placement", "Stop-loss vs structure"),
        ("obstacles", "Obstacle"),
        ("order_validity", "Order"),
    ):
        c = by_id.get(cid)
        if c and c.status in ("caution", "bad"):
            reasons.append(f"{prefix}: {c.message}")
    return Verdict(label=label, basis="conditional" if use_cond else "baseline",
                   reference=ref.label, reasons=reasons)


def validation_ref(
    validation: ValidationResult | None, symbol: str, timeframe: str
) -> ValidationRef:
    endpoint = f"/odds/validation/{symbol}?timeframe={timeframe}"
    if validation is None:
        return ValidationRef(available=False, summary="not validated (too little history)",
                             endpoint=endpoint)
    return ValidationRef(
        available=True,
        summary=validation.summary_line(),
        test_setups=validation.test_setups,
        calibration_error=round(validation.calibration_error, 4),
        brier=round(validation.scores["expanding"].brier, 4),
        brier_naive=round(validation.scores["naive"].brier, 4),
        conditional_beats_baseline=validation.conditional_beats_baseline,
        trend_note=None if validation.conditional_beats_baseline
        else "Trend context adds no measurable information here.",
        endpoint=endpoint,
    )
