"""Walk-forward validation of the Step 5 replay estimates, per instrument and timeframe.

Usage (PowerShell, from the repo root):
    apps\\api\\.venv\\Scripts\\python.exe scripts\\validate_odds.py BTCUSD XAUUSD EURUSD --timeframe H1

Uses the same candle cache as the API (a cold cache fetches up to 10,000 candles within
the provider budget). Prints a reliability table, Brier score and log-loss per
estimator, and whether the trend-conditional estimate beats the plain baseline out of
sample. The latest result is saved to apps/api/.cache/odds_validation/ for the API.

These are checks of HISTORICAL HIT RATES, not predictions.
"""

import argparse
import sys
import time
from pathlib import Path

API = Path(__file__).resolve().parent.parent / "apps" / "api"
sys.path.insert(0, str(API))

from app.config import Settings
from app.market.router import build_market_service, iso
from app.market.timeframes import Timeframe
from app.odds.config import DEFAULT_ODDS_CONFIG
from app.odds.service import replay_candles, validation_for


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("symbols", nargs="+")
    ap.add_argument("--timeframe", default="H1", choices=["M15", "H1", "H4"])
    ap.add_argument("--horizon", type=int, default=None)
    args = ap.parse_args()

    settings = Settings(_env_file=str(API / ".env"), cache_dir=API / ".cache")
    market = build_market_service(settings)
    tf = Timeframe(args.timeframe)
    horizon = args.horizon or DEFAULT_ODDS_CONFIG.horizon(tf)

    for raw in args.symbols:
        symbol = market.resolve_symbol(raw)
        t0 = time.perf_counter()
        candles = replay_candles(market, symbol, tf, DEFAULT_ODDS_CONFIG)
        t1 = time.perf_counter()
        r = validation_for(market, symbol, tf, horizon, candles.frame)
        t2 = time.perf_counter()
        print(f"\n=== {symbol} {tf.value}, horizon {horizon} bars ===")
        print(f"candles: {len(candles.frame):,}  ({candles.provider_calls} provider requests, "
              f"{t1 - t0:.1f}s)  validation {t2 - t1:.1f}s")
        if r is None:
            print("not validated: too little history")
            continue
        print(f"history {iso(r.first_open_time)} -> {iso(r.last_open_time)}, "
              f"test period from {iso(r.split_open_time)}")
        print(f"test setups {r.test_setups:,} (independent ~{r.independent_setups:,.0f}), "
              f"realised hit rate {r.base_rate:.3f}")
        print("\nreliability (expanding estimate):")
        print(f"  {'bucket':>11} {'n':>6} {'predicted':>10} {'realised':>9}")
        for b in r.reliability:
            if b.count:
                print(f"  {b.lower:4.1f}-{b.upper:3.1f}  {b.count:6d} {b.mean_predicted:10.3f} "
                      f"{b.realised_rate:9.3f}")
        print(f"  calibration error (count-weighted |pred-real|): {r.calibration_error * 100:.1f} points")
        print("\nscores (lower is better):")
        for name, s in r.scores.items():
            print(f"  {name:12} Brier {s.brier:.4f}  log-loss {s.log_loss:.4f}")
        print(f"\nreplay beats the naive random-walk formula: {'yes' if r.replay_beats_naive else 'no'}")
        print(f"trend-conditional applied to {r.conditional_applied_share:.0%} of setups; "
              f"Brier diff vs expanding {r.conditional_brier_diff:+.5f} "
              f"(SE {r.conditional_brier_diff_se:.5f}) -> conditional helps out of sample: "
              f"{'yes' if r.conditional_beats_baseline else 'no'}")
        print(r.summary_line())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
