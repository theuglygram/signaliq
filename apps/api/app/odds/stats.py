"""Small statistics helpers for the odds engine.

EFFECTIVE SAMPLE SIZE. A trial starts at every historical bar, so neighbouring trials
share most of their future bars and their outcomes are strongly correlated: 5,000
overlapping trials do not carry the information of 5,000 independent trades. As a
simple, conservative correction we divide by the mean number of bars a trial stays
open:  n_eff = n / mean_bars_to_resolution.  A trade lasting 20 bars overlaps roughly
20 neighbours, so about one trial in 20 is "new information". All intervals use n_eff.
"""

import math


def wilson(rate: float, n_eff: float, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a proportion, with a (possibly fractional) n."""
    if n_eff <= 0 or math.isnan(rate):
        return (0.0, 1.0)
    denom = 1 + z * z / n_eff
    centre = (rate + z * z / (2 * n_eff)) / denom
    half = z * math.sqrt(rate * (1 - rate) / n_eff + z * z / (4 * n_eff * n_eff)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def mean_interval(mean: float, std: float, n_eff: float, z: float = 1.96) -> tuple[float, float]:
    """Normal-approximation interval for a mean (used for EV in R)."""
    if n_eff <= 1 or math.isnan(mean):
        return (-math.inf, math.inf)
    half = z * std / math.sqrt(n_eff)
    return (mean - half, mean + half)


def overlaps(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]


def break_even_rate(reward_risk: float) -> float:
    """Hit rate at which wins of `reward_risk` R pay for losses of 1 R."""
    return 1.0 / (1.0 + reward_risk)
