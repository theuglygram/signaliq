"""LIVE tests against the real Twelve Data API. Skipped unless: pytest --run-live

Each test costs one Twelve Data credit (3 in total) and is counted in the same
persistent daily budget the API uses (apps/api/.cache/provider_usage.db).
"""

import pytest

from app.config import get_settings
from app.market.providers.twelvedata import TwelveDataProvider
from app.market.ratelimit import RequestBudget
from app.market.sessions import FOREX, METALS
from app.market.timeframes import Timeframe, last_closed_open_time


@pytest.mark.live
@pytest.mark.parametrize("symbol", ["XAUUSD", "GBPUSD", "EURUSD"])
def test_live_h1_candles_are_sane(symbol: str) -> None:
    settings = get_settings()
    if settings.twelvedata_api_key is None:
        pytest.skip("SIGNALIQ_TWELVEDATA_API_KEY is not set")
    budget = RequestBudget(settings.cache_dir / "provider_usage.db", "twelvedata")
    provider = TwelveDataProvider(
        settings.twelvedata_api_key.get_secret_value(), budget, settings.twelvedata_base_url
    )
    used_before = budget.usage().used_today
    fetch = provider.get_candles(symbol, Timeframe.H1, limit=48)
    df = fetch.frame

    assert budget.usage().used_today == used_before + 1  # exactly one credit
    assert 0 < len(df) <= 48
    assert (df["high"] >= df[["open", "close", "low"]].max(axis=1)).all()
    assert (df["low"] <= df[["open", "close", "high"]].min(axis=1)).all()
    assert df["open_time"].is_unique and df["open_time"].is_monotonic_increasing
    assert df["volume"].isna().all()  # not reported for forex/metals
    calendar = METALS if symbol == "XAUUSD" else FOREX
    assert all(calendar.in_session(int(t), Timeframe.H1) for t in df["open_time"])
    # Closed only, by Twelve Data's clock.
    assert df["open_time"].iloc[-1] <= last_closed_open_time(fetch.server_time_ms, Timeframe.H1)
