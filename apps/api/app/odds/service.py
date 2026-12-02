"""Data access for Step 5: candles from the market cache, memoised validation.

Validation results are memoised per (symbol, timeframe, horizon, last candle) and the
latest one is also written to apps/api/.cache/odds_validation/ as JSON (git-ignored),
so scripts/validate_odds.py and the API share the same summary.
"""

import json
import threading
import time
from pathlib import Path

import pandas as pd

from app.analysis.config import DEFAULT_CONFIG, AnalysisConfig
from app.market.router import iso
from app.market.service import CandleResult, MarketDataService
from app.market.timeframes import Timeframe
from app.odds.config import DEFAULT_ODDS_CONFIG, OddsConfig
from app.odds.validation import ValidationResult, validate

_memo: dict[tuple, ValidationResult | None] = {}
_lock = threading.Lock()


def replay_candles(
    market: MarketDataService, symbol: str, timeframe: Timeframe, ocfg: OddsConfig
) -> CandleResult:
    """Up to `history_candles` closed candles (cache first; a cold cache fetches them
    within the provider budget, which raises a clear error when exhausted)."""
    return market.candles(symbol, timeframe, ocfg.history_candles)


def _store_dir(market: MarketDataService) -> Path:
    return Path(market.cache.path).parent / "odds_validation"


def validation_for(
    market: MarketDataService,
    symbol: str,
    timeframe: Timeframe,
    horizon: int,
    df: pd.DataFrame,
    acfg: AnalysisConfig = DEFAULT_CONFIG,
    ocfg: OddsConfig = DEFAULT_ODDS_CONFIG,
) -> ValidationResult | None:
    if df.empty:
        return None
    key = (symbol, timeframe.value, horizon, int(df["open_time"].iloc[-1]), len(df))
    with _lock:
        if key in _memo:
            return _memo[key]
    result = validate(df, timeframe.value, horizon, acfg, ocfg)
    with _lock:
        _memo[key] = result
    if result is not None:
        save_validation(market, symbol, result)
    return result


def save_validation(market: MarketDataService, symbol: str, result: ValidationResult) -> Path:
    d = _store_dir(market)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{symbol}_{result.timeframe}_h{result.horizon_bars}.json"
    doc = {
        "symbol": symbol,
        "computed_at": iso(time.time_ns() // 1_000_000),
        "first_open_at": iso(result.first_open_time),
        "last_open_at": iso(result.last_open_time),
        "split_open_at": iso(result.split_open_time),
        **result.to_dict(),
    }
    path.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return path
