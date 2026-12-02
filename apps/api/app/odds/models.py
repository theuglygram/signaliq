"""API models for Step 5 odds and suggestions.

Every rate here is a HISTORICAL HIT RATE OF SIMILAR SETUPS on the same instrument,
never a prediction, and is always reported with its sample size and 95% range.
"""

from typing import Literal

from pydantic import BaseModel

NOTE_SPREAD_INCLUDED = "Spread and slippage included (spread from your override file)."
NOTE_SPREAD_NOT_INCLUDED = "Spread and slippage not included."
DISCLAIMER = "Historical hit rate of similar setups, not a prediction."
SUGGESTION_DISCLAIMER = "Based on historical hit rates, not a prediction."

VerdictLabel = Literal["above_break_even", "near_break_even", "below_break_even", "not_available"]
ActionLabel = Literal[
    "take_as_given", "take_with_changes", "wait_for_better_entry", "no_measurable_edge", "skip"
]


class Interval(BaseModel):
    low: float
    high: float


class HitStats(BaseModel):
    n: int
    n_eff: float
    hits: int
    hit_rate: float | None
    hit_ci: Interval
    loss_rate: float | None
    timeout_rate: float | None
    break_even: float
    reward_risk: float
    ev_r: float | None
    ev_r_ci: Interval | None
    ev_usd: float | None  # at the signal's lot size (risk_usd x EV in R)
    # Outcome breakdown of the EV (exact): ev_r = ev_from_tp + ev_from_sl + ev_from_timeout.
    # ev_from_tp = hit_rate x reward_risk, ev_from_sl = -loss_rate x 1R,
    # ev_from_timeout = timeout_rate x timeout_mean_r (trades still open at the horizon).
    timeout_mean_r: float | None
    ev_from_tp: float | None
    ev_from_sl: float | None
    ev_from_timeout: float | None
    median_bars: float | None
    median_bars_to_hit: float | None
    ambiguous_share: float | None
    mean_mfe_r: float | None
    mean_mae_r: float | None
    too_few: bool


class PendingOut(BaseModel):
    order_type: str
    entry_distance_atr: float
    trigger_window_bars: int
    n_opportunities: int
    n_eff: float
    n_triggered: int
    p_triggered: float | None
    p_triggered_ci: Interval
    # Per signal opportunity (an order that never triggers counts as 0 R).
    combined_hit_rate: float | None
    combined_hit_ci: Interval
    combined_ev_r: float | None
    combined_ev_usd: float | None


class ConditionalOut(BaseModel):
    available: bool
    trend_state: str  # with / against / neutral / unknown (relative to the trade)
    trend_timeframe: str
    matching_trials: int
    stats: HitStats | None = None
    reason: str | None = None
    used_in_verdict: bool = False


class ExitLevel(BaseModel):
    label: str
    kind: Literal["tp", "r", "atr", "level"]
    price: float
    distance: float
    distance_atr: float
    reward_risk: float
    profit_usd: float | None
    stats: HitStats
    not_distinguishable: bool  # 95% range includes the break-even rate
    best_ev: bool = False


class Verdict(BaseModel):
    label: VerdictLabel
    basis: Literal["baseline", "conditional", "none"]
    reference: str  # which target the verdict is judged at
    reasons: list[str]


class ValidationRef(BaseModel):
    available: bool
    summary: str  # "Estimate check: ..." or "not validated"
    test_setups: int | None = None
    calibration_error: float | None = None
    brier: float | None = None
    brier_naive: float | None = None
    conditional_beats_baseline: bool | None = None
    trend_note: str | None = None
    endpoint: str


class CandlesUsed(BaseModel):
    timeframe: str
    count: int
    first_open_at: str | None
    last_open_at: str | None
    first_open_time: int | None
    last_open_time: int | None


class OddsParams(BaseModel):
    timeframe: str
    horizon_bars: int
    trigger_window_bars: int | None
    atr_now: float
    entry: float
    stop_loss: float
    sl_distance: float
    sl_atr: float
    entry_distance_atr: float | None
    spread_points: float
    spread_included: bool
    stop_fill_bar_policy: str
    risk_usd: float | None
    analyzed_at: str
    candles: CandlesUsed
    config: dict


class OddsReport(BaseModel):
    available: bool
    reason: str | None = None
    error_code: str | None = None
    disclaimer: str = DISCLAIMER
    spread_note: str = NOTE_SPREAD_NOT_INCLUDED
    policy_note: str | None = None  # how a stop order's fill bar is treated
    params: OddsParams | None = None
    reference_target: ExitLevel | None = None
    baseline: HitStats | None = None
    conditional: ConditionalOut | None = None
    pending: PendingOut | None = None
    exit_levels: list[ExitLevel] = []
    verdict: Verdict | None = None
    validation: ValidationRef | None = None
    timings_ms: dict[str, float] = {}


class Alternative(BaseModel):
    kind: Literal["original", "sl", "entry"]
    label: str
    description: str
    order_type: str
    entry: float
    stop_loss: float
    target: float
    sl_distance_atr: float
    stats: HitStats  # given triggered for pending orders
    p_triggered: float | None
    p_triggered_ci: Interval | None
    ev_r: float | None  # per signal opportunity (non-triggered = 0 R)
    ev_r_ci: Interval | None
    ev_usd_equal_risk: float | None  # at the recommended lot (same $ risk as the signal)
    risk_usd_at_signal_lot: float | None
    recommended_lot: float | None
    delta_ev_r: float | None
    delta_hit_rate: float | None
    train_ev_r: float | None
    test_ev_r: float | None
    held_out: bool | None  # better than the original on both halves
    meaningful: bool
    verdict: VerdictLabel
    note: str | None = None


class SuggestionsReport(BaseModel):
    available: bool
    reason: str | None = None
    action: ActionLabel | None = None
    action_label: str | None = None
    level: float | None = None  # for "wait for a better entry"
    changes: list[str] = []
    reasons: list[str] = []
    disclaimer: str = SUGGESTION_DISCLAIMER
    holdout_split_at: str | None = None
    alternatives: list[Alternative] = []
