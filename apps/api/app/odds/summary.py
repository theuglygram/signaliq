"""Turn per-trial replay outcomes into the reported statistics.

All rates come with a 95% interval computed on the EFFECTIVE sample size (see
stats.py): n_eff = n / mean bars a trial stays open (overlapping trials are correlated).
"""

import math
from dataclasses import dataclass

import numpy as np

from app.odds.config import OddsConfig
from app.odds.replay import SL, TIMEOUT, TP, Outcomes
from app.odds.stats import break_even_rate, mean_interval, wilson


@dataclass(frozen=True)
class RateStats:
    n: int
    n_eff: float
    hits: int
    hit_rate: float  # TP before SL
    hit_ci: tuple[float, float]
    loss_rate: float
    timeout_rate: float
    break_even: float  # 1 / (1 + RR)
    reward_risk: float
    ev_r: float  # mean realised R (timeouts at their realised R)
    ev_ci: tuple[float, float]
    # EV decomposition (exact): ev_r = ev_from_tp + ev_from_sl + ev_from_timeout, where
    # ev_from_tp = TP share x reward (R), ev_from_sl = -SL share x 1R, and
    # ev_from_timeout = timeout share x timeout_mean_r. Break-even 1/(1+RR) ignores
    # timeouts, so a hit rate below break-even can still have a positive EV.
    timeout_mean_r: float
    ev_from_tp: float
    ev_from_sl: float
    ev_from_timeout: float
    median_bars: float  # bars to resolution, all trials
    median_bars_to_hit: float  # bars to the target, winning trials only
    ambiguous_share: float
    mean_mfe_r: float
    mean_mae_r: float
    too_few: bool


@dataclass(frozen=True)
class PendingStats:
    n_opportunities: int
    n_eff: float
    n_triggered: int
    p_triggered: float
    p_triggered_ci: tuple[float, float]
    given_triggered: RateStats
    # Per signal opportunity: an order that never triggers counts as 0 R, not a loss.
    combined_hit_rate: float
    combined_hit_ci: tuple[float, float]
    combined_ev_r: float
    combined_ev_ci: tuple[float, float]


def _nan_median(x: np.ndarray) -> float:
    return float(np.median(x)) if len(x) else math.nan


def summarize(o: Outcomes, cfg: OddsConfig, mask: np.ndarray | None = None) -> RateStats:
    """Statistics over TRIGGERED trials (all trials for market orders)."""
    keep = o.triggered if mask is None else (o.triggered & mask)
    out, r, bars = o.outcome[keep], o.r[keep], o.bars[keep]
    n = int(keep.sum())
    be = break_even_rate(o.reward_risk)
    if n == 0:
        nan = math.nan
        return RateStats(
            n=0, n_eff=0.0, hits=0, hit_rate=nan, hit_ci=(0.0, 1.0), loss_rate=nan,
            timeout_rate=nan, break_even=be, reward_risk=o.reward_risk, ev_r=nan,
            ev_ci=(-math.inf, math.inf), timeout_mean_r=nan, ev_from_tp=nan, ev_from_sl=nan,
            ev_from_timeout=nan, median_bars=nan, median_bars_to_hit=nan,
            ambiguous_share=nan, mean_mfe_r=nan, mean_mae_r=nan, too_few=True,
        )
    hits = int((out == TP).sum())
    n_eff = n / max(1.0, float(bars.mean()))
    rate = hits / n
    ev = float(r.mean())
    return RateStats(
        n=n,
        n_eff=n_eff,
        hits=hits,
        hit_rate=rate,
        hit_ci=wilson(rate, n_eff, cfg.z),
        loss_rate=float((out == SL).mean()),
        timeout_rate=float((out == TIMEOUT).mean()),
        break_even=be,
        reward_risk=o.reward_risk,
        ev_r=ev,
        ev_ci=mean_interval(ev, float(r.std()), n_eff, cfg.z),
        timeout_mean_r=float(r[out == TIMEOUT].mean()) if (out == TIMEOUT).any() else math.nan,
        ev_from_tp=float(r[out == TP].sum() / n),
        ev_from_sl=float(r[out == SL].sum() / n),
        ev_from_timeout=float(r[out == TIMEOUT].sum() / n),
        median_bars=_nan_median(bars),
        median_bars_to_hit=_nan_median(bars[out == TP]),
        ambiguous_share=float(o.ambiguous[keep].mean()),
        mean_mfe_r=float(o.mfe_r[keep].mean()),
        mean_mae_r=float(o.mae_r[keep].mean()),
        too_few=n < cfg.min_trials,
    )


def summarize_pending(
    o: Outcomes, cfg: OddsConfig, mask: np.ndarray | None = None
) -> PendingStats:
    keep = np.ones(len(o), dtype=bool) if mask is None else mask
    n = int(keep.sum())
    trig = o.triggered[keep]
    span = (o.wait + o.bars)[keep]
    n_eff = n / max(1.0, float(span.mean())) if n else 0.0
    p = float(trig.mean()) if n else math.nan
    combined_hits = (o.outcome[keep] == TP) & trig
    ch = float(combined_hits.mean()) if n else math.nan
    r = o.r[keep]
    ev = float(r.mean()) if n else math.nan
    return PendingStats(
        n_opportunities=n,
        n_eff=n_eff,
        n_triggered=int(trig.sum()),
        p_triggered=p,
        p_triggered_ci=wilson(p, n_eff, cfg.z),
        given_triggered=summarize(o, cfg, keep),
        combined_hit_rate=ch,
        combined_hit_ci=wilson(ch, n_eff, cfg.z),
        combined_ev_r=ev,
        combined_ev_ci=mean_interval(ev, float(r.std()) if n else math.nan, n_eff, cfg.z),
    )
