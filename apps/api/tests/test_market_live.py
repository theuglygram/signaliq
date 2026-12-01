"""LIVE test against the real Binance API. Skipped unless: pytest --run-live"""

import pytest

from app.config import get_settings
from app.market.providers.binance import BinanceProvider
from app.market.timeframes import Timeframe, last_closed_open_time


@pytest.mark.live
@pytest.mark.parametrize("timeframe", [Timeframe.H1, Timeframe.H4])
def test_live_btc_candles_are_sane(timeframe: Timeframe) -> None:
    provider = BinanceProvider(get_settings().binance_base_url)
    fetch = provider.get_candles("BTCUSD", timeframe, limit=1500)  # spans two pages
    df = fetch.frame

    assert len(df) > 1000
    assert (df["high"] >= df["low"]).all()
    assert (df["high"] >= df[["open", "close"]].max(axis=1)).all()
    assert (df["low"] <= df[["open", "close"]].min(axis=1)).all()
    assert df["open_time"].is_unique
    assert df["open_time"].is_monotonic_increasing
    # Spaced by the timeframe (Binance has had rare outages, so allow larger multiples).
    diffs = df["open_time"].diff().dropna()
    assert (diffs % timeframe.ms == 0).all()
    assert (diffs == timeframe.ms).mean() > 0.99
    # Closed only: the newest candle is the last one closed by Binance's clock.
    assert df["open_time"].iloc[-1] == last_closed_open_time(fetch.server_time_ms, timeframe)

    price = provider.get_latest_price("BTCUSD").price
    assert price > 0
