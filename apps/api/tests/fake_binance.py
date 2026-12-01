"""SYNTHETIC TEST FIXTURE: a fake Binance API for unit tests only.

Generates deterministic, obviously artificial candles (prices around 50,000 that
step by the candle index) in Binance's exact kline response format. It is NOT
market data and must never be used outside tests.

Also loads the RECORDED Binance responses in tests/fixtures/binance/, which are
real responses captured once for parsing tests and labelled as fixtures.
"""

import json
from pathlib import Path
from typing import Any

import httpx

FIXTURES = Path(__file__).parent / "fixtures" / "binance"

_INTERVAL_MS = {"5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


def recorded(name: str) -> Any:
    """Body of a recorded Binance response fixture."""
    doc = json.loads((FIXTURES / name).read_text())
    assert doc["_fixture"].startswith("TEST FIXTURE ONLY")
    return doc["response"]


def synthetic_kline(open_time: int, step: int) -> list:
    base = 50_000 + (open_time // step) % 1000
    return [
        open_time,
        f"{base:.8f}",
        f"{base + 10:.8f}",
        f"{base - 10:.8f}",
        f"{base + 5:.8f}",
        "1.50000000",
        open_time + step - 1,
        "0",
        1,
        "0",
        "0",
        "0",
    ]


class FakeBinance:
    """In-memory Binance stand-in used through httpx.MockTransport."""

    def __init__(self, server_now: int, *, listing_ms: int = 0) -> None:
        self.server_now = server_now
        self.listing_ms = listing_ms
        self.gaps: set[int] = set()  # open times that "don't exist" on the exchange
        self.calls: list[httpx.Request] = []
        # Queue of canned responses (status, json, headers) served before normal ones.
        self.queued: list[tuple[int, Any, dict[str, str]]] = []
        self.price = "60683.80000000"

    def kline_calls(self) -> list[httpx.Request]:
        return [r for r in self.calls if r.url.path == "/api/v3/klines"]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.queued:
            status, body, headers = self.queued.pop(0)
            return httpx.Response(status, json=body, headers=headers)
        path = request.url.path
        params = request.url.params
        if path == "/api/v3/time":
            return httpx.Response(200, json={"serverTime": self.server_now})
        if path == "/api/v3/ticker/price":
            return httpx.Response(200, json={"symbol": params["symbol"], "price": self.price})
        if path == "/api/v3/klines":
            step = _INTERVAL_MS[params["interval"]]
            start = int(params.get("startTime", 0))
            end = int(params.get("endTime", self.server_now))
            limit = min(int(params.get("limit", 500)), 1000)
            first = max(start, self.listing_ms)
            first = -(-first // step) * step
            rows = []
            t = first
            # Like Binance, include the in-progress candle if it falls in range.
            while t <= min(end, self.server_now) and len(rows) < limit:
                if t not in self.gaps:
                    rows.append(synthetic_kline(t, step))
                t += step
            return httpx.Response(200, json=rows)
        return httpx.Response(404, json={"code": -1, "msg": "not found"})

    def client(self) -> httpx.Client:
        return httpx.Client(
            base_url="https://fake-binance.test", transport=httpx.MockTransport(self.handler)
        )
