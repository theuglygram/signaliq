"""Walk-forward validation: do the replay estimates match what happened afterwards?

For a grid of test setups (both directions, several SL sizes and reward:risk ratios)
placed at bars in the LAST 30% of history, we compute the estimate the engine would
have given at that moment, using ONLY trials whose data ended at or before that bar
(`end_index <= j`, so nothing after the setup is ever used), and compare it with the
setup's realised outcome (1 = target before stop within the horizon, else 0).

Estimators compared:
- train:       trials that ended inside the first 70% of history (fixed train set).
- expanding:   every trial that ended before the setup (what the app uses).
- rolling:     trials that ended within the last `validation_rolling_bars` bars.
- conditional: like expanding, but only trials whose trend state (relative to the
               trade direction) matched the setup's; falls back to expanding when
               fewer than `min_conditional_trials` match.
- naive:       the driftless random-walk formula sl / (sl + tp), which uses no data.

Scores: Brier (mean squared error, lower is better) and log-loss. Reliability table:
setups bucketed by the expanding estimate, mean predicted vs realised rate.

Whether trend context helps: the per-setup Brier difference (conditional - expanding)
must be negative by more than 2 standard errors. Setups overlap in time, so the
standard error uses an effective count of independent setups:
n_ind = test bars / mean bars to resolution (the same idea as n_eff in stats.py).
"""

import math
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from app.analysis.config import AnalysisConfig
from app.odds.config import OddsConfig
from app.odds.replay import NO_TREND, TP, Bars, simulate, trend_states


@dataclass(frozen=True)
class Bucket:
    lower: float
    upper: float
    count: int
    mean_predicted: float | None
    realised_rate: float | None


@dataclass(frozen=True)
class Score:
    brier: float
    log_loss: float


@dataclass(frozen=True)
class ValidationResult:
    timeframe: str
    horizon_bars: int
    candles: int
    first_open_time: int
    last_open_time: int
    split_open_time: int  # first bar of the test period
    test_setups: int
    independent_setups: float
    base_rate: float  # realised hit rate over the test setups
    scores: dict[str, Score]  # train / expanding / rolling / conditional / naive
    reliability: list[Bucket]
    calibration_error: float  # count-weighted mean |predicted - realised|, in rate units
    conditional_applied_share: float
    conditional_brier_diff: float  # conditional - expanding (negative = better)
    conditional_brier_diff_se: float
    conditional_beats_baseline: bool
    replay_beats_naive: bool

    def to_dict(self) -> dict:
        return asdict(self)

    def summary_line(self) -> str:
        pts = self.calibration_error * 100
        return (
            f"Estimate check: predicted vs realised within {pts:.1f} points over "
            f"{self.test_setups:,} test setups"
        )


def _score(p: np.ndarray, y: np.ndarray) -> Score:
    pc = np.clip(p, 1e-6, 1 - 1e-6)
    return Score(
        brier=float(np.mean((p - y) ** 2)),
        log_loss=float(-np.mean(y * np.log(pc) + (1 - y) * np.log(1 - pc))),
    )


def validate(
    df: pd.DataFrame,
    timeframe: str,
    horizon: int,
    acfg: AnalysisConfig,
    ocfg: OddsConfig,
) -> ValidationResult | None:
    """None when there is too little history for a meaningful test."""
    df = df.reset_index(drop=True)
    bars = Bars.from_frame(df, ocfg.atr_period)
    n = len(bars)
    if n < ocfg.validation_min_candles:
        return None
    split = int(n * ocfg.validation_train_share)
    combos = build_combos(df, bars, horizon, acfg, ocfg)
    rng = np.random.default_rng(ocfg.validation_seed)
    # Candidate test setups: (combo, trial position) with the setup bar in the test period
    # and enough earlier trials.
    pairs = []
    for ci, c in enumerate(combos):
        k_train = int(np.searchsorted(c["end"], split, "left"))
        if k_train < ocfg.validation_min_trials:
            continue
        pos = np.flatnonzero(c["idx"] >= split)
        pairs += [(ci, int(p)) for p in pos]
    if len(pairs) < 50:
        return None
    take = rng.choice(len(pairs), size=min(ocfg.validation_samples, len(pairs)), replace=False)

    rows = []
    for t in take:
        ci, p = pairs[t]
        c = combos[ci]
        y = c["hit"][p]
        p_train, p_exp, p_roll, p_cond, applied = estimates_at(c, p, split, ocfg)
        naive = c["sl"] / (c["sl"] + c["sl"] * c["rr"])
        rows.append((y, p_train, p_exp, p_roll, p_cond, naive, applied, c["bars"][p]))

    arr = np.array([r[:6] for r in rows], dtype=float)
    y = arr[:, 0]
    names = ("train", "expanding", "rolling", "conditional", "naive")
    scores = {name: _score(arr[:, k + 1], y) for k, name in enumerate(names)}
    applied = np.array([r[6] for r in rows])
    mean_bars = float(np.mean([r[7] for r in rows]))

    p_exp = arr[:, 2]
    edges = np.linspace(0, 1, ocfg.validation_buckets + 1)
    which = np.clip(np.digitize(p_exp, edges) - 1, 0, ocfg.validation_buckets - 1)
    buckets, err = [], 0.0
    for b in range(ocfg.validation_buckets):
        m = which == b
        cnt = int(m.sum())
        mp = float(p_exp[m].mean()) if cnt else None
        rr_ = float(y[m].mean()) if cnt else None
        if cnt:
            err += cnt * abs(mp - rr_)
        buckets.append(Bucket(float(edges[b]), float(edges[b + 1]), cnt, mp, rr_))

    n_ind = max(1.0, min(len(rows), (n - split) / max(1.0, mean_bars)))
    diff = (arr[:, 4] - y) ** 2 - (p_exp - y) ** 2
    se = float(diff.std() / math.sqrt(n_ind))
    naive_diff = (p_exp - y) ** 2 - (arr[:, 5] - y) ** 2
    naive_se = float(naive_diff.std() / math.sqrt(n_ind))
    return ValidationResult(
        timeframe=timeframe,
        horizon_bars=horizon,
        candles=n,
        first_open_time=int(bars.open_time[0]),
        last_open_time=int(bars.open_time[-1]),
        split_open_time=int(bars.open_time[split]),
        test_setups=len(rows),
        independent_setups=round(n_ind, 1),
        base_rate=float(y.mean()),
        scores=scores,
        reliability=buckets,
        calibration_error=err / len(rows),
        conditional_applied_share=float(applied.mean()),
        conditional_brier_diff=float(diff.mean()),
        conditional_brier_diff_se=se,
        conditional_beats_baseline=bool(diff.mean() < 0 and -diff.mean() > 2 * se),
        replay_beats_naive=bool(naive_diff.mean() < 0 and -naive_diff.mean() > 2 * naive_se),
    )


def estimates_at(c: dict, p: int, split: int, ocfg: OddsConfig) -> tuple[float, float, float, float, bool]:
    """(train, expanding, rolling, conditional, conditional_applied) for the setup at trial
    position p, using ONLY trials with end_index <= the setup bar (no look-ahead)."""
    j = int(c["idx"][p])
    cum = c["cum"]
    k_tr = int(np.searchsorted(c["end"], split, "left"))
    k_hi = int(np.searchsorted(c["end"], j, "right"))
    k_lo = int(np.searchsorted(c["end"], j - ocfg.validation_rolling_bars, "right"))
    p_train = cum[k_tr] / k_tr
    p_exp = cum[k_hi] / k_hi
    p_roll = (
        (cum[k_hi] - cum[k_lo]) / (k_hi - k_lo)
        if k_hi - k_lo >= ocfg.validation_min_trials
        else p_exp
    )
    rel = int(c["rel"][p])
    if rel in c["cum_rel"]:
        cnt, hits = c["cum_rel"][rel]
        if cnt[k_hi] >= ocfg.min_conditional_trials:
            return p_train, p_exp, p_roll, hits[k_hi] / cnt[k_hi], True
    return p_train, p_exp, p_roll, p_exp, False


def build_combos(
    df: pd.DataFrame, bars: Bars, horizon: int, acfg: AnalysisConfig, ocfg: OddsConfig
) -> list[dict]:
    """Replay every grid setup once over all bars (estimates then use prefix sums)."""
    states = trend_states(df, acfg)
    combos = []
    for direction in (1, -1):
        for sl in ocfg.validation_sl_atr:
            for rr in ocfg.validation_rr:
                o = simulate(bars, direction, sl, [sl * rr], horizon)[0]
                if len(o) == 0:
                    continue
                hit = (o.outcome == TP).astype(float)
                rel = states[o.index] * direction  # +1 with, -1 against, 0 neutral
                rel = np.where(states[o.index] == NO_TREND, 99, rel)
                combos.append(
                    {
                        "sl": sl, "rr": rr, "dir": direction, "idx": o.index, "end": o.end_index,
                        "hit": hit, "cum": np.r_[0.0, np.cumsum(hit)], "rel": rel,
                        "cum_rel": {
                            s: (np.r_[0, np.cumsum(rel == s)], np.r_[0.0, np.cumsum(hit * (rel == s))])
                            for s in (1, 0, -1)
                        },
                        "bars": o.bars,
                    }
                )
    return combos
