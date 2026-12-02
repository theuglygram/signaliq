"""Internal candle representation: a validated pandas DataFrame.

Numeric choice: OHLCV are float64.
- Analysis (indicators, historical replay) runs on numpy/pandas, which need floats.
- Binance sends decimal strings with at most 8 decimals. Prices like 61222.53
  convert to the nearest float64 (~15-17 significant digits) and round-trip back
  to the same decimal string, so nothing visible is lost at these magnitudes.
- Money arithmetic shown to the user (risk/reward in dollars) is done separately
  with Decimal in the signal parser; do not compute account money from these floats
  without converting through Decimal(str(x)).

open_time is int64 epoch milliseconds in UTC (candle OPEN time). For daily candles of
weekly-session instruments (forex, metals) it is 00:00 UTC of the trading date; see
app/market/sessions.py.

volume is NaN when the provider does not report volume (Twelve Data forex and metals).
NaN means "not available", never zero; indicators that need volume return NaN.
"""

from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from app.market.errors import ProviderBadDataError
from app.market.timeframes import Timeframe

if TYPE_CHECKING:
    from app.market.sessions import SessionCalendar

COLUMNS = ["open_time", "open", "high", "low", "close", "volume"]
PRICE_COLUMNS = ["open", "high", "low", "close"]
DTYPES = {"open_time": "int64", **{c: "float64" for c in [*PRICE_COLUMNS, "volume"]}}


def empty_frame() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype=t) for c, t in DTYPES.items()})


def frame_from_rows(rows: list[tuple]) -> pd.DataFrame:
    """Rows of (open_time, open, high, low, close, volume); values may be strings."""
    if not rows:
        return empty_frame()
    try:
        df = pd.DataFrame(rows, columns=COLUMNS).astype(DTYPES)
    except (ValueError, TypeError) as exc:
        raise ProviderBadDataError(f"Candle data could not be read as numbers: {exc}") from exc
    return df


def validate_candles(df: pd.DataFrame, timeframe: Timeframe) -> pd.DataFrame:
    """Check schema and basic OHLC sanity. Returns a clean, sorted copy."""
    if list(df.columns) != COLUMNS:
        raise ProviderBadDataError(f"Unexpected candle columns: {list(df.columns)}")
    df = df.astype(DTYPES).sort_values("open_time", kind="stable").reset_index(drop=True)
    if df.empty:
        return df

    problems: list[str] = []
    if df[["open_time", *PRICE_COLUMNS]].isna().to_numpy().any():
        problems.append("missing values")
    if not np.isfinite(df[PRICE_COLUMNS].to_numpy()).all():
        problems.append("non-finite values")
    if np.isinf(df["volume"].to_numpy()).any():
        problems.append("infinite volume")
    if df["open_time"].duplicated().any():
        problems.append("duplicate open times")
    if (df["open_time"] % timeframe.ms != 0).any():
        problems.append(f"open times not aligned to {timeframe.value}")
    if (df[PRICE_COLUMNS] <= 0).to_numpy().any():
        problems.append("non-positive prices")
    if (df["volume"] < 0).any():
        problems.append("negative volume")
    if (df["high"] < df[["open", "close", "low"]].max(axis=1)).any():
        problems.append("high below open/close/low")
    if (df["low"] > df[["open", "close", "high"]].min(axis=1)).any():
        problems.append("low above open/close/high")
    if problems:
        raise ProviderBadDataError(f"Invalid candle data: {', '.join(problems)}.")
    return df


def count_missing(
    df: pd.DataFrame, timeframe: Timeframe, calendar: "SessionCalendar | None" = None
) -> int:
    """Expected candles absent between the first and last open time.

    With a session calendar, slots inside a market closure (weekends) are not expected,
    so a weekend is never counted as missing data.
    """
    if len(df) < 2:
        return 0
    first, last = int(df["open_time"].iloc[0]), int(df["open_time"].iloc[-1])
    if calendar is None:
        expected = (last - first) // timeframe.ms + 1
    else:
        expected = calendar.expected_count(first, last, timeframe)
    return max(0, expected - len(df))
