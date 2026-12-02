"""Market-data tests. All provider traffic is mocked; no network access.

Data sources used here are TEST FIXTURES only:
- recorded Binance responses (tests/fixtures/binance/*.json), and
- synthetic candles from tests/fake_binance.py.
"""

from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.market.cache import CandleCache
from app.market.errors import (
    MarketNotConnectedError,
    ProviderBadDataError,
    ProviderError,
    ProviderGeoBlockedError,
    ProviderRateLimitedError,
    ProviderTimeoutError,
    UnknownSymbolError,
)
from app.market.providers.binance import CAVEAT, BinanceProvider
from app.market.service import MarketDataService
from app.market.timeframes import Timeframe
from tests.fake_binance import FakeBinance, recorded

H1 = Timeframe.H1.ms
T0 = 1_796_130_000_000  # an exact hour boundary (UTC)
NOW = T0 + 30 * 60_000  # 30 minutes into the T0 candle, so T0 is still open
LAST_CLOSED = T0 - H1


@pytest.fixture
def fake() -> FakeBinance:
    return FakeBinance(server_now=NOW)


@pytest.fixture
def sleeps() -> list[float]:
    return []


@pytest.fixture
def provider(fake: FakeBinance, sleeps: list[float]) -> BinanceProvider:
    return BinanceProvider(
        "https://fake-binance.test",
        client=fake.client(),
        sleep=sleeps.append,
        clock_ms=lambda: fake.server_now,
    )


@pytest.fixture
def service(provider: BinanceProvider, fake: FakeBinance, tmp_path: Path) -> MarketDataService:
    return MarketDataService(
        provider,
        CandleCache(tmp_path / "candles.db"),
        price_ttl_s=5,
        clock_ms=lambda: fake.server_now,
    )


# -- parsing recorded Binance responses ----------------------------------------------


def _recorded_transport(routes: dict[str, tuple[int, object]]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        status, body = routes[request.url.path]
        return httpx.Response(status, json=body)

    return httpx.Client(base_url="https://fake-binance.test", transport=httpx.MockTransport(handler))


def test_parses_recorded_klines_and_drops_in_progress_candle() -> None:
    klines = recorded("klines_btcusdt_1h.json")
    server_time = recorded("server_time.json")
    client = _recorded_transport(
        {"/api/v3/time": (200, server_time), "/api/v3/klines": (200, klines)}
    )
    p = BinanceProvider("https://fake-binance.test", client=client)
    fetch = p.get_candles("BTCUSD", Timeframe.H1, limit=5)

    df = fetch.frame
    # The recorded 5th kline was still open at the recorded server time.
    assert len(klines) == 5
    assert int(klines[-1][6]) >= server_time["serverTime"]
    assert len(df) == 4
    assert list(df.columns) == ["open_time", "open", "high", "low", "close", "volume"]
    assert str(df["open_time"].dtype) == "int64"
    assert str(df["close"].dtype) == "float64"
    assert df["open_time"].tolist() == [int(k[0]) for k in klines[:4]]
    assert df["open"].iloc[0] == float(klines[0][1])
    assert (df["close"].astype(str) == [str(float(k[4])) for k in klines[:4]]).all()


def test_parses_recorded_price() -> None:
    body = recorded("ticker_price_btcusdt.json")
    p = BinanceProvider(
        "https://fake-binance.test",
        client=_recorded_transport({"/api/v3/ticker/price": (200, body)}),
    )
    quote = p.get_latest_price("BTCUSD")
    assert quote.provider_symbol == "BTCUSDT"
    assert quote.price == Decimal(body["price"])
    assert quote.source.quote_currency == "USDT"
    assert quote.source.label == "Binance spot, USDT"
    assert "CFD" in quote.source.caveat


def test_recorded_invalid_symbol_error_is_surfaced() -> None:
    p = BinanceProvider(
        "https://fake-binance.test",
        client=_recorded_transport(
            {"/api/v3/ticker/price": (400, recorded("error_invalid_symbol.json"))}
        ),
    )
    with pytest.raises(ProviderError, match="Invalid symbol"):
        p.get_latest_price("BTCUSD")


def test_symbol_mapping() -> None:
    p = BinanceProvider("https://fake-binance.test", client=httpx.Client())
    assert p.provider_symbol("BTCUSD") == "BTCUSDT"
    assert p.provider_symbol("ETHUSD") == "ETHUSDT"
    with pytest.raises(UnknownSymbolError):
        p.provider_symbol("XAUUSD")


# -- pagination and closed candles ---------------------------------------------------


def test_paginates_across_multiple_pages(provider: BinanceProvider, fake: FakeBinance) -> None:
    fetch = provider.get_candles("BTCUSD", Timeframe.H1, limit=2500)
    df = fetch.frame
    assert len(fake.kline_calls()) == 3  # 1000 + 1000 + 500
    assert len(df) == 2500
    assert df["open_time"].is_monotonic_increasing
    assert df["open_time"].is_unique
    assert df["open_time"].diff().dropna().eq(H1).all()
    assert df["open_time"].iloc[-1] == LAST_CLOSED
    starts = [int(r.url.params["startTime"]) for r in fake.kline_calls()]
    assert starts == [LAST_CLOSED - 2499 * H1, LAST_CLOSED - 1499 * H1, LAST_CLOSED - 499 * H1]


def test_never_returns_the_in_progress_candle(provider: BinanceProvider, fake: FakeBinance) -> None:
    fake.server_now = T0 + 1  # T0 candle opened 1 ms ago
    df = provider.get_candles("BTCUSD", Timeframe.H1, start_ms=T0 - 3 * H1, end_ms=T0 + H1).frame
    assert df["open_time"].tolist() == [T0 - 3 * H1, T0 - 2 * H1, T0 - H1]


def test_candle_closes_exactly_at_boundary(provider: BinanceProvider, fake: FakeBinance) -> None:
    fake.server_now = T0  # T0-H1 candle's close_time is T0-1 < T0, so it is closed
    df = provider.get_candles("BTCUSD", Timeframe.H1, limit=1).frame
    assert df["open_time"].tolist() == [T0 - H1]


def test_candle_with_future_close_time_is_dropped(
    provider: BinanceProvider, fake: FakeBinance
) -> None:
    # Backstop: even if the provider reports a candle in range as not yet closed, drop it.
    ok = [LAST_CLOSED - H1, "100", "110", "90", "105", "1", LAST_CLOSED - 1, "0", 1, "0", "0", "0"]
    odd = [LAST_CLOSED, "100", "110", "90", "105", "1", NOW + 5, "0", 1, "0", "0", "0"]
    fake.queued += [(200, {"serverTime": NOW}, {}), (200, [ok, odd], {})]
    df = provider.get_candles("BTCUSD", Timeframe.H1, limit=2).frame
    assert df["open_time"].tolist() == [LAST_CLOSED - H1]


def test_invalid_candle_data_is_rejected(provider: BinanceProvider, fake: FakeBinance) -> None:
    bad = [[LAST_CLOSED, "100", "90", "95", "98", "1", LAST_CLOSED + H1 - 1, "0", 1, "0", "0", "0"]]
    fake.queued += [(200, {"serverTime": NOW}, {}), (200, bad, {})]
    with pytest.raises(ProviderBadDataError, match="high below"):
        provider.get_candles("BTCUSD", Timeframe.H1, limit=1)


# -- rate limits, geo-block and transient errors -------------------------------------


def test_429_with_long_retry_after_raises_and_blocks_further_calls(
    provider: BinanceProvider, fake: FakeBinance
) -> None:
    fake.queued.append((429, {"code": -1003, "msg": "Too many requests"}, {"Retry-After": "30"}))
    with pytest.raises(ProviderRateLimitedError) as exc:
        provider.get_latest_price("BTCUSD")
    assert exc.value.retry_after_s == 30
    assert exc.value.headers == {"Retry-After": "30"}

    calls_before = len(fake.calls)
    with pytest.raises(ProviderRateLimitedError):
        provider.get_latest_price("BTCUSD")
    assert len(fake.calls) == calls_before  # did not hit Binance again

    fake.server_now += 31_000
    assert provider.get_latest_price("BTCUSD").price == Decimal("60683.8")


def test_429_with_short_retry_after_is_retried(
    provider: BinanceProvider, fake: FakeBinance, sleeps: list[float]
) -> None:
    fake.queued.append((429, {"code": -1003, "msg": "slow down"}, {"Retry-After": "1"}))
    quote = provider.get_latest_price("BTCUSD")
    assert quote.price == Decimal("60683.8")
    assert sleeps == [1]


def test_418_ban_is_not_retried(provider: BinanceProvider, fake: FakeBinance) -> None:
    fake.queued.append((418, {"code": -1003, "msg": "banned"}, {"Retry-After": "120"}))
    with pytest.raises(ProviderRateLimitedError, match="banned"):
        provider.get_latest_price("BTCUSD")
    assert len(fake.calls) == 1


@pytest.mark.parametrize("status", [451, 403])
def test_geo_block_is_a_clear_error(
    provider: BinanceProvider, fake: FakeBinance, status: int
) -> None:
    fake.queued.append((status, {"code": 0, "msg": "Service unavailable from a restricted location"}, {}))
    with pytest.raises(ProviderGeoBlockedError, match="data-api.binance.vision"):
        provider.get_latest_price("BTCUSD")


def test_server_errors_are_retried_then_succeed(
    provider: BinanceProvider, fake: FakeBinance, sleeps: list[float]
) -> None:
    fake.queued += [(503, {"msg": "busy"}, {}), (502, {"msg": "busy"}, {})]
    assert provider.get_latest_price("BTCUSD").price == Decimal("60683.8")
    assert len(sleeps) == 2


def test_timeouts_give_up_after_bounded_retries(sleeps: list[float]) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("timed out", request=request)

    client = httpx.Client(base_url="https://x.test", transport=httpx.MockTransport(handler))
    p = BinanceProvider("https://x.test", client=client, sleep=sleeps.append, max_retries=2)
    with pytest.raises(ProviderTimeoutError):
        p.get_latest_price("BTCUSD")
    assert len(calls) == 3


# -- cache ---------------------------------------------------------------------------


def test_cache_hit_makes_no_network_call(service: MarketDataService, fake: FakeBinance) -> None:
    first = service.candles("BTCUSD", Timeframe.H1, 300)
    assert first.provider_calls == 1
    assert len(first.frame) == 300
    calls_after_first = len(fake.calls)

    second = service.candles("BTCUSD", Timeframe.H1, 300)
    assert second.provider_calls == 0
    assert len(fake.calls) == calls_after_first
    assert second.frame.equals(first.frame)


def test_only_new_closed_candles_are_fetched_later(
    service: MarketDataService, fake: FakeBinance
) -> None:
    service.candles("BTCUSD", Timeframe.H1, 300)
    fake.server_now += 2 * H1  # two more candles have closed
    fake.calls.clear()

    result = service.candles("BTCUSD", Timeframe.H1, 300)
    (call,) = fake.kline_calls()
    assert int(call.url.params["startTime"]) == LAST_CLOSED + H1
    assert int(call.url.params["endTime"]) == LAST_CLOSED + 2 * H1
    assert result.frame["open_time"].iloc[-1] == LAST_CLOSED + 2 * H1
    assert len(result.frame) == 300


def test_fills_only_the_missing_range(service: MarketDataService, fake: FakeBinance) -> None:
    service.candles("BTCUSD", Timeframe.H1, 100)
    fake.calls.clear()

    result = service.candles("BTCUSD", Timeframe.H1, 250)
    (call,) = fake.kline_calls()
    assert int(call.url.params["startTime"]) == LAST_CLOSED - 249 * H1
    assert int(call.url.params["endTime"]) == LAST_CLOSED - 100 * H1
    assert len(result.frame) == 250
    assert result.frame["open_time"].diff().dropna().eq(H1).all()


def test_exchange_gaps_are_remembered_and_backfilled(
    service: MarketDataService, fake: FakeBinance
) -> None:
    gap = {LAST_CLOSED - 10 * H1, LAST_CLOSED - 11 * H1, LAST_CLOSED - 12 * H1}
    fake.gaps |= gap

    result = service.candles("BTCUSD", Timeframe.H1, 50)
    # Still 50 real candles: the window is extended back past the gap.
    assert len(result.frame) == 50
    assert not set(result.frame["open_time"]) & gap
    assert result.missing_candles == 3

    fake.calls.clear()
    again = service.candles("BTCUSD", Timeframe.H1, 50)
    assert fake.calls == []  # the gap is known-empty, not re-fetched
    assert again.frame.equals(result.frame)


def test_never_caches_unfinished_candles(
    service: MarketDataService, fake: FakeBinance, tmp_path: Path
) -> None:
    service.candles("BTCUSD", Timeframe.H1, 10)
    count, _, last = service.cache.summary("BTCUSD", Timeframe.H1)
    assert last == LAST_CLOSED
    assert count == 10


def test_stops_at_listing_date_when_asking_for_more_than_exists(
    service: MarketDataService, fake: FakeBinance
) -> None:
    fake.listing_ms = LAST_CLOSED - 39 * H1  # only 40 closed candles exist
    result = service.candles("BTCUSD", Timeframe.H1, 100)
    assert len(result.frame) == 40
    assert result.frame["open_time"].iloc[0] == fake.listing_ms


def test_latest_price_uses_short_ttl(service: MarketDataService, fake: FakeBinance) -> None:
    a = service.latest_price("BTCUSD")
    b = service.latest_price("btc/usd")
    assert (a.cached, b.cached) == (False, True)
    assert len(fake.calls) == 1
    fake.server_now += 5_001
    c = service.latest_price("BTCUSD")
    assert c.cached is False
    assert len(fake.calls) == 2


def test_service_rejects_unknown_and_unconnected_symbols(service: MarketDataService) -> None:
    with pytest.raises(UnknownSymbolError):
        service.latest_price("DOGEUSD")
    with pytest.raises(MarketNotConnectedError):
        service.candles("XAUUSD", Timeframe.H1, 10)


def test_coverage_reads_cache_only(service: MarketDataService, fake: FakeBinance) -> None:
    service.candles("BTCUSD", Timeframe.H4, 20)
    fake.calls.clear()
    cov = {c.timeframe: c for c in service.coverage("BTCUSD")}
    assert fake.calls == []
    assert cov[Timeframe.H4].count == 20
    assert cov[Timeframe.H1].count == 0
    assert cov[Timeframe.H4].missing_candles == 0


# -- HTTP API ------------------------------------------------------------------------


@pytest.fixture
def client(service: MarketDataService) -> TestClient:
    return TestClient(create_app(Settings(), market_service=service))


def test_api_lists_markets(client: TestClient) -> None:
    body = client.get("/markets").json()
    status = {m["symbol"]: m["status"] for m in body["instruments"]}
    assert status == {
        "BTCUSD": "connected",
        "ETHUSD": "connected",
        "EURUSD": "not_connected",
        "GBPUSD": "not_connected",
        "XAUUSD": "not_connected",
        "XAGUSD": "not_connected",
    }
    gold = next(m for m in body["instruments"] if m["symbol"] == "XAUUSD")
    assert gold["source"] is None and "No market-data provider" in gold["message"]
    btc = next(m for m in body["instruments"] if m["symbol"] == "BTCUSD")
    assert btc["market"]["open"] is True and btc["market"]["calendar"] == "24x7"
    assert btc["contract_size_source"] == "default"
    assert [p["name"] for p in body["providers"]] == ["binance"]
    assert body["providers"][0]["usage"] is None


def test_api_price(client: TestClient) -> None:
    body = client.get("/markets/BTCUSD/price").json()
    assert body["price"] == 60683.8
    assert body["provider_symbol"] == "BTCUSDT"
    assert body["fetched_at"].endswith("Z")
    assert body["source"]["label"] == "Binance spot, USDT"
    assert body["source"]["caveat"] == CAVEAT


def test_api_candles(client: TestClient) -> None:
    body = client.get("/markets/btcusd/candles", params={"timeframe": "H1", "limit": 5}).json()
    assert body["count"] == 5
    assert body["closed_only"] is True
    assert body["last_open_time"] == LAST_CLOSED
    assert body["first_open_time"] == LAST_CLOSED - 4 * H1
    assert [c["open_time"] for c in body["candles"]] == [LAST_CLOSED - i * H1 for i in range(4, -1, -1)]
    assert body["source"]["quote_currency"] == "USDT"


@pytest.mark.parametrize(
    "params",
    [{"timeframe": "H2"}, {"timeframe": "h1"}, {"limit": 0}, {"limit": 10_001}, {"limit": "abc"}],
)
def test_api_validates_query(client: TestClient, params: dict) -> None:
    r = client.get("/markets/BTCUSD/candles", params=params)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"


def test_api_unknown_and_unconnected_symbols(client: TestClient) -> None:
    r = client.get("/markets/DOGEUSD/price")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "unknown_symbol"
    r = client.get("/markets/XAUUSD/candles")
    assert r.status_code == 501
    assert r.json()["error"]["code"] == "market_not_connected"


def test_api_rate_limit_error_format(client: TestClient, fake: FakeBinance) -> None:
    fake.queued.append((429, {"msg": "Too many requests"}, {"Retry-After": "45"}))
    r = client.get("/markets/BTCUSD/price")
    assert r.status_code == 503
    assert r.headers["Retry-After"] == "45"
    error = r.json()["error"]
    assert error["code"] == "provider_rate_limited"
    assert error["details"] == {"retry_after_seconds": 45}
    assert error["request_id"]
    # Provider status reflects the failure, and no price is invented.
    markets = client.get("/markets").json()
    assert markets["providers"][0]["last_error_code"] == "provider_rate_limited"


def test_api_geo_block_error_format(client: TestClient, fake: FakeBinance) -> None:
    fake.queued += [(451, {"msg": "restricted location"}, {})]
    r = client.get("/markets/BTCUSD/candles")
    assert r.status_code == 502
    assert r.json()["error"]["code"] == "provider_geo_blocked"
