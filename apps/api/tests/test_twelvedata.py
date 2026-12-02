"""Twelve Data provider, rate limiter, market sessions and routing. No network access.

Data used here are TEST FIXTURES only:
- recorded Twelve Data responses (tests/fixtures/twelvedata/*.json, key removed), and
- synthetic candles from tests/fake_twelvedata.py.
"""

import json
import logging
import math
import sqlite3
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.instruments import (
    DEFAULT_INSTRUMENTS,
    InstrumentOverrideError,
    apply_overrides,
    lookup_instrument,
)
from app.main import create_app
from app.market.cache import CandleCache
from app.market.candles import count_missing
from app.market.errors import (
    MarketNotConnectedError,
    ProviderAuthError,
    ProviderDailyLimitError,
    ProviderNotConfiguredError,
    ProviderRateLimitedError,
)
from app.market.providers.binance import BinanceProvider
from app.market.providers.twelvedata import CAVEAT, MISSING_KEY, TwelveDataProvider
from app.market.ratelimit import RequestBudget
from app.market.router import build_market_service
from app.market.service import MarketDataService
from app.market.sessions import FOREX, METALS
from app.market.timeframes import Timeframe
from app.signals.parser import parse_signal
from tests.fake_binance import FakeBinance
from tests.fake_twelvedata import FakeTwelveData, recorded

H1 = Timeframe.H1.ms
KEY = "TEST-KEY-not-real-7f3a9c2e1b"  # TEST FIXTURE, not a real key


def ms(text: str) -> int:
    fmt = "%Y-%m-%d %H:%M" if " " in text else "%Y-%m-%d"
    return int(datetime.strptime(text, fmt).replace(tzinfo=UTC).timestamp() * 1000)


# Tuesday 2026-12-01 21:30 UTC: forex open. The previous weekend (US winter time):
# closed Fri 2026-11-27 22:00 UTC (17:00 New York) -> Sun 2026-11-29 22:00 UTC (forex)
# or 23:00 UTC (metals, 18:00 New York).
NOW = ms("2026-12-01 21:30")
FRI_CLOSE = ms("2026-11-27 22:00")
SUN_FX_OPEN = ms("2026-11-29 22:00")
SUN_METALS_OPEN = ms("2026-11-29 23:00")


@pytest.fixture
def fake() -> FakeTwelveData:
    return FakeTwelveData(server_now=NOW)


def make_provider(
    tmp_path: Path, fake: FakeTwelveData, *, key: str | None = KEY, per_minute: int = 8,
    per_day: int = 800, max_wait_s: float = 75,
) -> TwelveDataProvider:
    def sleep(seconds: float) -> None:  # waiting moves both clocks forward
        fake.server_now += int(seconds * 1000)

    budget = RequestBudget(
        tmp_path / "usage.db", "twelvedata", per_minute=per_minute, per_day=per_day,
        max_wait_s=max_wait_s, clock_ms=lambda: fake.server_now, sleep=sleep,
    )
    return TwelveDataProvider(
        key, budget, "https://fake-twelvedata.test", client=fake.client(),
        sleep=sleep, clock_ms=lambda: fake.server_now,
    )


@pytest.fixture
def provider(tmp_path: Path, fake: FakeTwelveData) -> TwelveDataProvider:
    return make_provider(tmp_path, fake)


@pytest.fixture
def service(provider: TwelveDataProvider, fake: FakeTwelveData, tmp_path: Path) -> MarketDataService:
    binance = BinanceProvider(
        "https://fake-binance.test", client=FakeBinance(server_now=NOW).client(),
        clock_ms=lambda: fake.server_now,
    )
    return MarketDataService(
        [binance, provider], CandleCache(tmp_path / "candles.db"), clock_ms=lambda: fake.server_now
    )


# -- sessions -------------------------------------------------------------------------


def test_weekend_closure_follows_new_york_time() -> None:
    assert FOREX.closures(ms("2026-11-28"), ms("2026-11-28 01:00")) == [(FRI_CLOSE, SUN_FX_OPEN)]
    assert METALS.closures(ms("2026-11-28"), ms("2026-11-28 01:00")) == [
        (FRI_CLOSE, SUN_METALS_OPEN)
    ]
    # US summer time: one hour earlier in UTC.
    assert FOREX.closures(ms("2026-07-18"), ms("2026-07-18 01:00")) == [
        (ms("2026-07-17 21:00"), ms("2026-07-19 21:00"))
    ]


@pytest.mark.parametrize(
    ("calendar", "open_time", "tf", "expected"),
    [
        (FOREX, "2026-11-27 21:00", Timeframe.H1, True),  # last Friday hour
        (FOREX, "2026-11-27 22:00", Timeframe.H1, False),  # closed
        (FOREX, "2026-11-28 12:00", Timeframe.H1, False),  # Saturday
        (FOREX, "2026-11-29 21:00", Timeframe.H1, False),
        (FOREX, "2026-11-29 22:00", Timeframe.H1, True),  # Sunday open
        (METALS, "2026-11-29 22:00", Timeframe.H1, False),  # metals open an hour later
        (METALS, "2026-11-29 23:00", Timeframe.H1, True),
        (FOREX, "2026-11-27 20:00", Timeframe.H4, True),  # 20-24h overlaps 20-22h open
        (FOREX, "2026-11-28 00:00", Timeframe.H4, False),
        (FOREX, "2026-11-29 20:00", Timeframe.H4, True),  # overlaps the 22:00 open
        (FOREX, "2026-11-28", Timeframe.D1, False),  # Saturday label
        (FOREX, "2026-11-30", Timeframe.D1, True),
    ],
)
def test_in_session(calendar, open_time: str, tf: Timeframe, expected: bool) -> None:
    assert calendar.in_session(ms(open_time), tf) is expected


def test_expected_count_excludes_the_weekend() -> None:
    week_start, week_end = ms("2026-11-23"), ms("2026-11-29 23:00")  # Mon 00:00..Sun 23:00
    assert FOREX.expected_count(week_start, week_end, Timeframe.H1) == 168 - 48
    assert METALS.expected_count(week_start, week_end, Timeframe.H1) == 168 - 49
    assert FOREX.expected_count(ms("2026-11-23"), ms("2026-11-29"), Timeframe.D1) == 5


def test_trading_day_and_market_state() -> None:
    assert FOREX.trading_date(ms("2026-11-29 22:30")).isoformat() == "2026-11-30"  # Sun eve
    assert FOREX.trading_date(ms("2026-11-30 21:59")).isoformat() == "2026-11-30"
    assert FOREX.trading_date(ms("2026-11-30 22:00")).isoformat() == "2026-12-01"
    closed = FOREX.state(ms("2026-11-28 12:00"))
    assert (closed.open, closed.closed_since_ms, closed.reopens_at_ms) == (
        False, FRI_CLOSE, SUN_FX_OPEN
    )
    assert FOREX.state(NOW).open is True
    assert FOREX.state(NOW).next_close_ms == ms("2026-12-04 22:00")


# -- recorded responses -----------------------------------------------------------------


def _recorded_provider(tmp_path: Path, routes: dict[str, tuple[int, object]], now: int):
    def handler(request: httpx.Request) -> httpx.Response:
        status, body = routes[request.url.path]
        date = email_date(now)
        return httpx.Response(status, json=body, headers={"Date": date})

    budget = RequestBudget(tmp_path / "u.db", "twelvedata", clock_ms=lambda: now)
    client = httpx.Client(base_url="https://x.test", transport=httpx.MockTransport(handler))
    return TwelveDataProvider(KEY, budget, "https://x.test", client=client, clock_ms=lambda: now)


def email_date(now: int) -> str:
    import email.utils

    return email.utils.format_datetime(datetime.fromtimestamp(now // 1000, UTC), usegmt=True)


def test_parses_recorded_time_series_and_drops_in_progress_candle(tmp_path: Path) -> None:
    status, body = recorded("time_series_eurusd_1h.json")
    captured_at = ms("2026-12-01 21:02")  # the 21:00 candle was still in progress
    p = _recorded_provider(tmp_path, {"/time_series": (status, body)}, captured_at)
    fetch = p.get_candles("EURUSD", Timeframe.H1, start_ms=ms("2026-11-30 16:00"),
                          end_ms=ms("2026-12-01 21:00"), limit=None)
    df = fetch.frame
    assert int(df["open_time"].iloc[-1]) == ms("2026-12-01 20:00")
    assert len(df) == 29  # 30 recorded rows minus the in-progress one
    assert df["volume"].isna().all()  # forex has no volume: NaN, never 0
    assert df["close"].iloc[-1] == float(body["values"][-2]["close"])
    assert fetch.covered_end == ms("2026-12-01 20:00")


def test_parses_recorded_price_and_errors(tmp_path: Path) -> None:
    p = _recorded_provider(tmp_path, {"/price": recorded("price_xauusd.json")}, NOW)
    q = p.get_latest_price("XAUUSD")
    assert q.price == Decimal("3609.97798") and q.provider_symbol == "XAU/USD"
    assert q.source.caveat == CAVEAT
    assert CAVEAT.startswith("Twelve Data (spot), may differ from the broker's price")

    p = _recorded_provider(tmp_path, {"/price": recorded("error_bad_key.json")}, NOW)
    with pytest.raises(ProviderAuthError) as exc:
        p.get_latest_price("EURUSD")
    assert "SIGNALIQ_TWELVEDATA_API_KEY" in exc.value.message

    p = _recorded_provider(tmp_path, {"/time_series": recorded("error_data_not_found.json")}, NOW)
    fetch = p.get_candles("EURUSD", Timeframe.H1, start_ms=ms("2019-01-01"),
                          end_ms=ms("2019-01-02"), limit=None)
    assert fetch.frame.empty and fetch.covered_start == ms("2019-01-01")


def test_symbol_mapping_and_silver_is_unavailable(provider: TwelveDataProvider) -> None:
    assert provider.supported_symbols() == ("XAUUSD", "GBPUSD", "EURUSD")
    assert provider.provider_symbol("GBPUSD") == "GBP/USD"
    assert "Grow plan" in (provider.unavailable_reason("XAGUSD") or "")


# -- candles: pagination, closed-only, weekends ---------------------------------------------


def test_paginates_backwards_with_end_date(provider: TwelveDataProvider, fake: FakeTwelveData) -> None:
    end = ms("2026-12-01 20:00")
    start = end - 11_999 * H1  # 12,000 hourly slots -> pages of 5000, 5000, 2000
    fetch = provider.get_candles("EURUSD", Timeframe.H1, start_ms=start, end_ms=end, limit=None)
    calls = fake.series_calls()
    assert len(calls) == 3
    assert calls[0]["end_date"] == "2026-12-01 20:00:00"
    first_page_earliest = end - 4_999 * H1
    assert calls[1]["end_date"] == datetime.fromtimestamp(
        (first_page_earliest - H1) / 1000, UTC
    ).strftime("%Y-%m-%d %H:%M:%S")
    assert all(c["outputsize"] == "5000" and c["start_date"] == calls[0]["start_date"] for c in calls)
    times = fetch.frame["open_time"].tolist()
    assert times == sorted(set(times))
    assert len(times) == FOREX.expected_count(start, end, Timeframe.H1)  # no gaps, no extras


def test_never_returns_the_in_progress_candle(provider: TwelveDataProvider, fake: FakeTwelveData) -> None:
    fake.server_now = ms("2026-12-01 21:00") + 1  # 21:00 candle just opened
    df = provider.get_candles("EURUSD", Timeframe.H1, limit=5).frame
    assert int(df["open_time"].iloc[-1]) == ms("2026-12-01 20:00")
    fake.server_now = ms("2026-12-01 22:00")  # 21:00 candle closes exactly now
    df = provider.get_candles("EURUSD", Timeframe.H1, limit=5).frame
    assert int(df["open_time"].iloc[-1]) == ms("2026-12-01 21:00")


def test_weekend_candles_from_the_feed_are_dropped(provider: TwelveDataProvider) -> None:
    fetch = provider.get_candles(
        "EURUSD", Timeframe.H1, start_ms=ms("2026-11-27 12:00"), end_ms=ms("2026-11-30 03:00"),
        limit=None,
    )
    times = set(fetch.frame["open_time"].tolist())
    assert ms("2026-11-27 21:00") in times and ms("2026-11-29 22:00") in times
    assert not any(FRI_CLOSE <= t < SUN_FX_OPEN for t in times)
    # ...but the whole range is reported as covered, so it is never re-fetched.
    assert (fetch.covered_start, fetch.covered_end) == (ms("2026-11-27 12:00"), ms("2026-11-30 03:00"))


def test_daily_bars_use_the_new_york_close(provider: TwelveDataProvider, fake: FakeTwelveData) -> None:
    df = provider.get_candles("EURUSD", Timeframe.D1, limit=5).frame
    labels = [datetime.fromtimestamp(t / 1000, UTC).date().isoformat() for t in df["open_time"]]
    assert labels == ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30"]
    monday = df.iloc[-1]
    # Monday's trading day = Sun 22:00 UTC .. Mon 21:00 UTC (last hour), 24 H1 candles.
    h1 = provider.get_candles("EURUSD", Timeframe.H1, start_ms=SUN_FX_OPEN,
                              end_ms=ms("2026-11-30 21:00"), limit=None).frame
    assert len(h1) == 24
    assert monday["open"] == h1["open"].iloc[0]
    assert monday["close"] == h1["close"].iloc[-1]
    assert monday["high"] == h1["high"].max() and monday["low"] == h1["low"].min()
    assert math.isnan(monday["volume"])
    # Twelve Data's own daily interval is never requested.
    assert all(c["interval"] == "1h" for c in fake.series_calls())


def test_metals_monday_starts_an_hour_later(provider: TwelveDataProvider) -> None:
    df = provider.get_candles("XAUUSD", Timeframe.D1, limit=1).frame
    h1 = provider.get_candles("XAUUSD", Timeframe.H1, start_ms=SUN_METALS_OPEN,
                              end_ms=SUN_METALS_OPEN, limit=None).frame
    assert df["open"].iloc[0] == h1["open"].iloc[0]


# -- service and cache ------------------------------------------------------------------


def test_cached_candles_cost_no_requests_and_weekend_is_not_missing(
    service: MarketDataService, fake: FakeTwelveData
) -> None:
    r = service.candles("EURUSD", Timeframe.H1, 100)  # spans the weekend
    assert len(r.frame) == 100 and r.provider_calls == 1
    assert r.missing_candles == 0
    n = len(fake.calls)
    again = service.candles("EURUSD", Timeframe.H1, 100)
    assert len(fake.calls) == n and again.provider_calls == 0
    cov = {c.timeframe: c for c in service.coverage("EURUSD")}[Timeframe.H1]
    assert cov.missing_candles == 0 and cov.ranges == 1


def test_covered_range_extends_incrementally(service: MarketDataService, fake: FakeTwelveData) -> None:
    service.candles("GBPUSD", Timeframe.H1, 50)
    fake.calls.clear()
    fake.server_now += 3 * H1
    r = service.candles("GBPUSD", Timeframe.H1, 50)
    calls = fake.series_calls()
    assert len(calls) == 1
    assert calls[0]["start_date"] == "2026-12-01 21:00:00"  # only the new hours
    # At 00:30 the last closed hour is 23:00.
    assert int(r.frame["open_time"].iloc[-1]) == ms("2026-12-01 23:00")
    ranges = service.cache.coverage("GBPUSD", Timeframe.H1)
    assert len(ranges) == 1 and ranges[0][1] == ms("2026-12-01 23:00")  # merged, not new


def test_weekend_gap_is_never_fetched_again(service: MarketDataService, fake: FakeTwelveData) -> None:
    fake.server_now = ms("2026-11-28 12:00")  # Saturday
    r = service.candles("EURUSD", Timeframe.H1, 30)
    assert int(r.frame["open_time"].iloc[-1]) == ms("2026-11-27 21:00")
    fake.calls.clear()
    fake.server_now = ms("2026-11-29 12:00")  # still the weekend, a day later
    r = service.candles("EURUSD", Timeframe.H1, 30)
    assert fake.calls == []  # the new hours are all inside the closure: no request
    assert r.missing_candles == 0
    fake.server_now = ms("2026-11-29 23:30")  # Sunday open: one request for the new hours
    r = service.candles("EURUSD", Timeframe.H1, 30)
    assert [(c["start_date"], c["end_date"]) for c in fake.series_calls()] == [
        ("2026-11-29 11:00:00", "2026-11-29 22:00:00")
    ]
    assert int(r.frame["open_time"].iloc[-1]) == SUN_FX_OPEN


def test_real_outage_still_counts_as_missing(service: MarketDataService, fake: FakeTwelveData) -> None:
    fake.missing = {ms("2026-12-01 10:00")}
    r = service.candles("EURUSD", Timeframe.H1, 20)
    assert r.missing_candles == 1
    assert count_missing(r.frame, Timeframe.H1) == 1  # also without a calendar


def test_cache_migrates_old_not_null_volume(tmp_path: Path) -> None:
    db = tmp_path / "old.db"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TABLE candles (symbol TEXT NOT NULL, timeframe TEXT NOT NULL, "
            "open_time INTEGER NOT NULL, open REAL NOT NULL, high REAL NOT NULL, "
            "low REAL NOT NULL, close REAL NOT NULL, volume REAL NOT NULL, "
            "PRIMARY KEY (symbol, timeframe, open_time)) WITHOUT ROWID"
        )
        conn.execute("INSERT INTO candles VALUES ('BTCUSD','H1',0,1,2,0.5,1.5,7)")
    conn.close()
    cache = CandleCache(db)
    assert cache.load("BTCUSD", Timeframe.H1, 0, 0)["volume"].tolist() == [7.0]
    with sqlite3.connect(db) as conn:
        notnull = {r[1]: r[3] for r in conn.execute("PRAGMA table_info(candles)")}
    conn.close()
    assert notnull["volume"] == 0


# -- rate limiter and budget ---------------------------------------------------------------


class FakeClock:
    def __init__(self, now: int) -> None:
        self.now = now
        self.sleeps: list[float] = []

    def __call__(self) -> int:
        return self.now

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += int(s * 1000)


def test_eight_per_minute_spacing(tmp_path: Path) -> None:
    clock = FakeClock(NOW)
    budget = RequestBudget(tmp_path / "u.db", "td", clock_ms=clock, sleep=clock.sleep)
    for _ in range(8):
        budget.acquire()
    assert clock.sleeps == []
    budget.acquire()  # the 9th waits until the first leaves the rolling minute
    assert len(clock.sleeps) == 1 and 60 <= clock.sleeps[0] <= 62
    assert budget.usage().used_today == 9


def test_daily_cap_persists_across_restarts(tmp_path: Path) -> None:
    clock = FakeClock(NOW)
    make = lambda: RequestBudget(tmp_path / "u.db", "td", per_day=3, clock_ms=clock, sleep=clock.sleep)
    budget = make()
    for _ in range(3):
        budget.acquire()
    restarted = make()
    assert restarted.usage().used_today == 3 and restarted.usage().exhausted
    with pytest.raises(ProviderDailyLimitError) as exc:
        restarted.acquire()
    assert exc.value.code == "provider_daily_limit" and exc.value.status_code == 503
    assert exc.value.retry_after_s == (ms("2026-12-02") - NOW) // 1000
    clock.now = ms("2026-12-02 00:00")  # new UTC day
    restarted.acquire()
    assert restarted.usage().used_today == 1


def test_wait_longer_than_allowed_is_an_error(tmp_path: Path) -> None:
    clock = FakeClock(NOW)
    budget = RequestBudget(tmp_path / "u.db", "td", per_minute=1, max_wait_s=5,
                           clock_ms=clock, sleep=clock.sleep)
    budget.acquire()
    with pytest.raises(ProviderRateLimitedError):
        budget.acquire()


def test_provider_spends_one_credit_per_request(provider: TwelveDataProvider, fake: FakeTwelveData) -> None:
    provider.get_latest_price("EURUSD")
    provider.get_candles("EURUSD", Timeframe.H1, limit=10)
    assert provider.usage().used_today == len(fake.calls) == 2


def test_provider_reported_minute_limit_waits_then_retries(
    provider: TwelveDataProvider, fake: FakeTwelveData
) -> None:
    fake.queued.append((429, {"code": 429, "status": "error", "message": (
        "You have run out of API credits for the current minute. 9 API credits were used, "
        "with the current limit being 8.")}))
    before = fake.server_now
    q = provider.get_latest_price("EURUSD")
    assert q.price == Decimal("1.23456") and len(fake.calls) == 2
    assert fake.server_now >= before // 60_000 * 60_000 + 60_000  # waited for the next minute


def test_provider_reported_daily_limit_stops_further_calls(
    provider: TwelveDataProvider, fake: FakeTwelveData
) -> None:
    fake.queued.append((429, {"code": 429, "status": "error",
                              "message": "You have run out of API credits for the day."}))
    with pytest.raises(ProviderDailyLimitError):
        provider.get_latest_price("EURUSD")
    with pytest.raises(ProviderDailyLimitError):
        provider.get_latest_price("EURUSD")
    assert len(fake.calls) == 1  # the second attempt never reached Twelve Data


def test_error_body_with_http_200_is_an_error(provider: TwelveDataProvider, fake: FakeTwelveData) -> None:
    fake.queued.append((200, {"code": 400, "status": "error", "message": "Invalid interval"}))
    with pytest.raises(Exception) as exc:
        provider.get_latest_price("EURUSD")
    assert "Invalid interval" in str(exc.value)


# -- missing key and secrecy -------------------------------------------------------------------


def test_missing_key_is_a_clear_error_without_any_request(tmp_path: Path, fake: FakeTwelveData) -> None:
    p = make_provider(tmp_path, fake, key=None)
    assert p.configured is False
    with pytest.raises(ProviderNotConfiguredError) as exc:
        p.get_latest_price("EURUSD")
    assert exc.value.message == MISSING_KEY and exc.value.status_code == 503
    assert fake.calls == []


def test_missing_key_reported_by_markets_endpoint(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, twelvedata_api_key=None, cache_dir=tmp_path)
    client = TestClient(create_app(settings, market_service=build_market_service(settings)))
    body = client.get("/markets").json()
    td = next(p for p in body["providers"] if p["name"] == "twelvedata")
    assert td["configured"] is False and "SIGNALIQ_TWELVEDATA_API_KEY" in td["message"]
    assert td["usage"]["used_today"] == 0 and td["usage"]["daily_limit"] == 800
    eur = next(m for m in body["instruments"] if m["symbol"] == "EURUSD")
    assert eur["status"] == "not_configured" and "apps/api/.env" in eur["message"]
    r = client.get("/markets/EURUSD/price")
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "provider_not_configured"


def test_key_never_appears_in_responses_or_logs(
    tmp_path: Path, fake: FakeTwelveData, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    provider = make_provider(tmp_path, fake)
    service = MarketDataService(provider, CandleCache(tmp_path / "c.db"),
                                clock_ms=lambda: fake.server_now)
    client = TestClient(create_app(Settings(_env_file=None), market_service=service))
    texts = [
        client.get("/markets").text,
        client.get("/markets/EURUSD/price").text,
        client.get("/markets/XAUUSD/candles", params={"limit": 3}).text,
        client.get("/markets/EURUSD/coverage").text,
        client.get("/markets/XAGUSD/price").text,
    ]
    # Error paths: a provider message that echoes the key, a 401, and a server error.
    fake.queued += [
        (400, {"code": 400, "status": "error", "message": f"bad request for apikey={KEY}"}),
        (401, {"code": 401, "status": "error", "message": "apikey incorrect"}),
        (500, {}), (500, {}), (500, {}),
    ]
    for path in ("/markets/GBPUSD/price", "/markets/GBPUSD/candles", "/markets/GBPUSD/price"):
        service._prices.clear()
        texts.append(client.get(path).text)
    texts.append(client.get("/markets").text)
    texts += [repr(provider), repr(Settings(_env_file=None, twelvedata_api_key=KEY))]
    texts += [r.getMessage() + json.dumps(r.__dict__, default=str) for r in caplog.records]
    assert any("<redacted>" in t for t in texts)  # the echoed key was scrubbed
    assert all(KEY not in t for t in texts)
    # The key is only ever sent in the Authorization header, never in the URL.
    assert set(fake.auth_headers) == {f"apikey {KEY}"}
    assert all(KEY not in json.dumps(params) for _, params in fake.calls)


# -- routing, market state, API -------------------------------------------------------------------


def test_provider_routing(service: MarketDataService) -> None:
    assert service.provider_for("BTCUSD").name == "binance"
    assert service.provider_for("ETHUSD").name == "binance"
    for symbol in ("XAUUSD", "GBPUSD", "EURUSD", "gold", "cable", "GBP/USD"):
        assert service.provider_for(symbol).name == "twelvedata"
    with pytest.raises(MarketNotConnectedError) as exc:
        service.provider_for("XAGUSD")
    assert "Grow plan" in exc.value.message


def test_price_while_market_closed_is_reused_and_flagged(
    service: MarketDataService, fake: FakeTwelveData
) -> None:
    client = TestClient(create_app(Settings(_env_file=None), market_service=service))
    fake.server_now = ms("2026-11-28 12:00")  # Saturday
    first = client.get("/markets/EURUSD/price").json()
    assert first["market"]["open"] is False
    assert "closed for the weekend" in first["market"]["note"]
    assert first["market"]["reopens_at"] == "2026-11-29T22:00:00.000Z"
    fake.server_now += 6 * H1  # far beyond the 60 s price TTL, still closed
    second = client.get("/markets/EURUSD/price").json()
    assert second["cached"] is True
    assert [path for path, _ in fake.calls] == ["/price"]


def test_markets_endpoint_lists_all_instruments(service: MarketDataService) -> None:
    client = TestClient(create_app(Settings(_env_file=None), market_service=service))
    service.candles("EURUSD", Timeframe.H1, 5)
    body = client.get("/markets").json()
    status = {m["symbol"]: m["status"] for m in body["instruments"]}
    assert status == {
        "BTCUSD": "connected", "ETHUSD": "connected", "EURUSD": "connected",
        "GBPUSD": "connected", "XAUUSD": "connected", "XAGUSD": "not_connected",
    }
    eur = next(m for m in body["instruments"] if m["symbol"] == "EURUSD")
    assert eur["provider"] == "twelvedata" and eur["market"]["calendar"] == "forex"
    assert eur["last_candle_at"] == "2026-12-01T20:00:00.000Z"
    assert eur["price_ttl_seconds"] == 60
    td = next(p for p in body["providers"] if p["name"] == "twelvedata")
    assert td["usage"]["used_today"] == 1 and td["usage"]["per_minute_limit"] == 8
    candles = client.get("/markets/EURUSD/candles", params={"limit": 2}).json()
    assert candles["candles"][0]["volume"] is None
    assert candles["market"]["open"] is True


# -- instruments and parser ----------------------------------------------------------------------


@pytest.mark.parametrize("alias", ["GBP/USD", "gbpusd", "GBP", "pound", "Cable"])
def test_gbp_aliases(alias: str) -> None:
    inst = lookup_instrument(alias)
    assert inst is not None and inst.symbol == "GBPUSD"
    assert inst.contract_size == Decimal(100000) and inst.provider == "twelvedata"


def test_overrides_are_applied_and_labelled() -> None:
    out = {i.symbol: i for i in apply_overrides(DEFAULT_INSTRUMENTS, {"contract_sizes": {"XAUUSD": 10}})}
    assert out["XAUUSD"].contract_size == Decimal(10)
    assert out["XAUUSD"].contract_size_source == "override"
    assert out["XAUUSD"].contract_size_assumed is False
    assert out["EURUSD"].contract_size_source == "default" and out["EURUSD"].contract_size_assumed


@pytest.mark.parametrize(
    "doc",
    [
        {"contract_sizes": {"US30": 1}},
        {"contract_sizes": {"XAUUSD": -1}},
        {"contract_sizes": {"XAUUSD": "lots"}},
        {"contract_sizes": {"XAUUSD": True}},
        {"sizes": {}},
        [],
    ],
)
def test_invalid_overrides_are_rejected(doc: object) -> None:
    with pytest.raises(InstrumentOverrideError):
        apply_overrides(DEFAULT_INSTRUMENTS, doc)


@pytest.mark.parametrize(
    ("text", "symbol"),
    [
        ("Buy US30 at 44000 SL 43800", "US30"),
        ("sell dow jones now sl 44500", "US30"),
        ("Buy NAS100 entry 21000 SL 20900", "US100"),
        ("short nasdaq, sl 21500", "US100"),
        ("BUY USTEC sl 20000", "US100"),
        ("Sell DJ30 sl 45000", "US30"),
    ],
)
def test_parser_says_indices_are_not_supported_yet(text: str, symbol: str) -> None:
    r = parse_signal(text)
    err = next(e for e in r.errors if e.field == "instrument")
    assert err.code == "instrument_not_supported_yet"
    assert err.message.startswith(f"{symbol} (") and "not supported yet" in err.message
    assert "GBPUSD" in err.message


def test_parser_reads_gbpusd() -> None:
    r = parse_signal("Sell GBP/USD entry 1.30500 SL 1.31000 lot 1")
    assert r.instrument is not None and r.instrument.symbol == "GBPUSD"
    assert r.instrument.contract_size_source == "default"
    assert r.risk_usd == Decimal("500.00")


def test_closed_is_decided_by_twelve_data_clock_not_ours(tmp_path: Path, fake: FakeTwelveData) -> None:
    fake.server_now = ms("2026-12-01 21:58")  # Twelve Data: the 21:00 candle is still open
    local_ahead = ms("2026-12-01 22:05")  # this PC's clock runs 7 minutes fast
    budget = RequestBudget(tmp_path / "u.db", "twelvedata", clock_ms=lambda: local_ahead)
    p = TwelveDataProvider(KEY, budget, "https://fake-twelvedata.test", client=fake.client(),
                           clock_ms=lambda: local_ahead)
    fetch = p.get_candles("EURUSD", Timeframe.H1, limit=3)
    assert int(fetch.frame["open_time"].iloc[-1]) == ms("2026-12-01 20:00")
    assert fetch.covered_end == ms("2026-12-01 20:00")  # so 21:00 is fetched again later


def test_override_file_is_loaded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.instruments import OVERRIDE_ENV, load_instruments

    f = tmp_path / "instruments.override.json"
    f.write_text('{"_note": "x", "contract_sizes": {"XAGUSD": 1000}}', encoding="utf-8")
    monkeypatch.setenv(OVERRIDE_ENV, str(f))
    silver = next(i for i in load_instruments() if i.symbol == "XAGUSD")
    assert silver.contract_size == Decimal(1000) and silver.contract_size_source == "override"
    f.write_text("{not json", encoding="utf-8")
    with pytest.raises(InstrumentOverrideError, match="not valid JSON"):
        load_instruments()
    monkeypatch.setenv(OVERRIDE_ENV, str(tmp_path / "absent.json"))
    assert all(i.contract_size_source == "default" for i in load_instruments())


def test_h4_is_built_from_h1_on_the_utc_grid(provider: TwelveDataProvider, fake: FakeTwelveData) -> None:
    fetch = provider.get_candles("EURUSD", Timeframe.H4, start_ms=ms("2026-11-27 08:00"),
                                 end_ms=ms("2026-11-30 04:00"), limit=None)
    df = fetch.frame.set_index("open_time")
    h1 = provider.get_candles("EURUSD", Timeframe.H1, start_ms=ms("2026-11-27 08:00"),
                              end_ms=ms("2026-11-30 07:00"), limit=None).frame.set_index("open_time")
    labels = [datetime.fromtimestamp(t / 1000, UTC).strftime("%a %H") for t in df.index]
    # Friday 20:00 bucket holds 20:00-21:59 (close 22:00); Sunday 20:00 holds 22:00-23:59.
    assert labels == ["Fri 08", "Fri 12", "Fri 16", "Fri 20", "Sun 20", "Mon 00", "Mon 04"]
    fri = ms("2026-11-27 08:00")
    hours = h1.loc[fri : fri + 3 * H1]
    assert df.loc[fri, "open"] == hours["open"].iloc[0]
    assert df.loc[fri, "close"] == hours["close"].iloc[-1]
    assert df.loc[fri, "high"] == hours["high"].max()
    assert df.loc[ms("2026-11-29 20:00"), "open"] == h1.loc[SUN_FX_OPEN, "open"]
    assert all(c["interval"] == "1h" for c in fake.series_calls())


def test_h4_bucket_is_returned_only_after_it_closes(provider: TwelveDataProvider, fake: FakeTwelveData) -> None:
    fake.server_now = ms("2026-12-01 19:59")  # the 16:00 bucket closes at 20:00
    assert int(provider.get_candles("EURUSD", Timeframe.H4, limit=2).frame["open_time"].iloc[-1]) == ms(
        "2026-12-01 12:00"
    )
    fake.server_now = ms("2026-12-01 20:00")
    assert int(provider.get_candles("EURUSD", Timeframe.H4, limit=2).frame["open_time"].iloc[-1]) == ms(
        "2026-12-01 16:00"
    )


def test_partial_first_bucket_at_start_of_history_is_dropped(
    provider: TwelveDataProvider, fake: FakeTwelveData
) -> None:
    fake.history_start = ms("2026-11-24 10:00")  # history begins inside the 08:00 bucket
    df = provider.get_candles("EURUSD", Timeframe.H4, start_ms=ms("2026-11-24 00:00"),
                              end_ms=ms("2026-11-24 20:00"), limit=None).frame
    assert int(df["open_time"].iloc[0]) == ms("2026-11-24 12:00")
