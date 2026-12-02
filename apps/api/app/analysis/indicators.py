"""Technical indicators, implemented in-house with numpy/pandas.

Conventions (documented because libraries differ):
- Input: CLOSED candles only, ascending by open_time. Output aligned to the input
  index. Where there is not enough data, the value is NaN, never a partial guess.
- EMA(n): alpha = 2/(n+1). Seeded with the simple average of the first n values at
  index n-1 (the common charting convention), then recursive.
- RSI(n) (Wilder): price changes from index 1. First average gain/loss = simple mean
  of the first n changes (value at index n), then avg = (prev*(n-1) + current)/n.
  RSI = 100 when average loss is 0 (and gain > 0); 50 when both are 0 (flat).
- MACD(f, s, sig): EMA(f) - EMA(s); signal = EMA(sig) of the MACD line, seeded on
  its first `sig` valid values; histogram = MACD - signal.
- ATR(n) (Wilder): true range needs the previous close, so TR starts at index 1.
  First ATR = mean of TR[1..n] (at index n), then atr = (prev*(n-1) + TR)/n.
- Bollinger(n, k): middle = SMA(n); bands = middle +/- k * population std (ddof=0),
  as Bollinger defined them. %B = (close - lower) / (upper - lower).
- Volume ratio(n): volume / mean of the PREVIOUS n volumes (the current candle is
  excluded so a spike is not diluted by itself).
"""

import numpy as np
import pandas as pd


def _series(values: pd.Series, out: np.ndarray) -> pd.Series:
    return pd.Series(out, index=values.index, dtype="float64")


def ema(values: pd.Series, period: int) -> pd.Series:
    x = values.to_numpy(dtype="float64")
    out = np.full(len(x), np.nan)
    if period < 1 or len(x) < period:
        return _series(values, out)
    alpha = 2.0 / (period + 1)
    out[period - 1] = x[:period].mean()
    for i in range(period, len(x)):
        out[i] = alpha * x[i] + (1 - alpha) * out[i - 1]
    return _series(values, out)


def _ema_from_first_valid(values: pd.Series, period: int) -> pd.Series:
    """EMA of a series that starts with NaNs (e.g. the MACD line)."""
    valid = values.dropna()
    out = pd.Series(np.nan, index=values.index, dtype="float64")
    if len(valid):
        out.loc[valid.index] = ema(valid, period)
    return out


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    x = close.to_numpy(dtype="float64")
    out = np.full(len(x), np.nan)
    if len(x) < period + 1:
        return _series(close, out)
    delta = np.diff(x)
    gains = np.clip(delta, 0, None)
    losses = np.clip(-delta, 0, None)
    avg_gain = gains[:period].mean()
    avg_loss = losses[:period].mean()

    def value(g: float, loss: float) -> float:
        if loss == 0:
            return 50.0 if g == 0 else 100.0
        return 100.0 - 100.0 / (1.0 + g / loss)

    out[period] = value(avg_gain, avg_loss)
    for i in range(period + 1, len(x)):
        avg_gain = (avg_gain * (period - 1) + gains[i - 1]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i - 1]) / period
        out[i] = value(avg_gain, avg_loss)
    return _series(close, out)


def macd(
    close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = _ema_from_first_valid(line, signal)
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1, skipna=False)
    tr.iloc[:1] = np.nan  # no previous close for the first candle
    return tr.astype("float64")


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    tr = true_range(df).to_numpy()
    out = np.full(len(tr), np.nan)
    if len(tr) < period + 1:
        return _series(df["close"], out)
    out[period] = tr[1 : period + 1].mean()
    for i in range(period + 1, len(tr)):
        out[i] = (out[i - 1] * (period - 1) + tr[i]) / period
    return _series(df["close"], out)


def bollinger(close: pd.Series, period: int = 20, num_std: float = 2.0) -> pd.DataFrame:
    middle = close.rolling(period, min_periods=period).mean()
    std = close.rolling(period, min_periods=period).std(ddof=0)
    upper = middle + num_std * std
    lower = middle - num_std * std
    width = upper - lower
    percent_b = (close - lower) / width.where(width != 0)
    return pd.DataFrame(
        {"upper": upper, "middle": middle, "lower": lower, "percent_b": percent_b}
    )


def volume_ratio(volume: pd.Series, period: int = 20) -> pd.Series:
    prior_avg = volume.shift(1).rolling(period, min_periods=period).mean()
    return (volume / prior_avg.where(prior_avg != 0)).astype("float64")


def compute_all(df: pd.DataFrame, cfg) -> pd.DataFrame:
    """All indicators for one timeframe, as columns aligned to `df`."""
    close = df["close"]
    m = macd(close, cfg.macd_fast, cfg.macd_slow, cfg.macd_signal)
    bb = bollinger(close, cfg.bb_period, cfg.bb_std)
    return pd.DataFrame(
        {
            "ema_fast": ema(close, cfg.ema_fast),
            "ema_mid": ema(close, cfg.ema_mid),
            "ema_slow": ema(close, cfg.ema_slow),
            "rsi": rsi(close, cfg.rsi_period),
            "macd": m["macd"],
            "macd_signal": m["signal"],
            "macd_hist": m["hist"],
            "atr": atr(df, cfg.atr_period),
            "bb_upper": bb["upper"],
            "bb_middle": bb["middle"],
            "bb_lower": bb["lower"],
            "bb_percent_b": bb["percent_b"],
            "volume_ratio": volume_ratio(df["volume"], cfg.volume_avg_period),
        },
        index=df.index,
    )
