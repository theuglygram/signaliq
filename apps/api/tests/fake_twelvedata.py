"""SYNTHETIC TEST FIXTURE: a fake Twelve Data API for unit tests only.

Behaves like the real API as observed on 2026-12-01:
- candles exist 24/7 (including weekends, when the real market is closed),
- the in-progress candle is included,
- start_date/end_date are inclusive UTC datetimes; a capped page holds the LATEST
  `outputsize` rows,
- an empty range answers 404 {"message": "Data not found"},
- the HTTP Date header carries the server clock.

Prices are obviously artificial (1.0 + index steps). NOT market data; never use
outside tests.

Also loads RECORDED Twelve Data responses from tests/fixtures/twelvedata/, captured once
for parsing tests (API key removed) and labelled as fixtures.
"""

import email.utils
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

FIXTURES = Path(__file__).parent / "fixtures" / "twelvedata"
_INTERVAL_MS = {"5min": 300_000, "15min": 900_000, "1h": 3_600_000, "4h": 14_400_000}


def recorded(name: str) -> Any:
    doc = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    assert doc["_fixture"].startswith("TEST FIXTURE ONLY")
    return doc["status_code"], doc["response"]


def _parse(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).timestamp() * 1000)


def _fmt(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%d %H:%M:%S")


def synthetic_value(open_time: int, step: int) -> dict[str, str]:
    base = 1.0 + ((open_time // step) % 1000) * 0.0001
    return {
        "datetime": _fmt(open_time),
        "open": f"{base:.5f}",
        "high": f"{base + 0.0005:.5f}",
        "low": f"{base - 0.0005:.5f}",
        "close": f"{base + 0.0002:.5f}",
    }


class FakeTwelveData:
    def __init__(self, server_now: int, history_start: int = 0, price: str = "1.23456") -> None:
        self.server_now = server_now
        self.history_start = history_start
        self.price = price
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.auth_headers: list[str | None] = []
        self.queued: list[tuple[int, Any]] = []  # forced responses, used first
        self.missing: set[int] = set()  # open times the provider lacks (outages)

    def _response(self, status: int, body: Any) -> httpx.Response:
        return httpx.Response(
            status,
            json=body,
            headers={"Date": email.utils.format_datetime(
                datetime.fromtimestamp(self.server_now // 1000, UTC), usegmt=True
            )},
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.calls.append((request.url.path, params))
        self.auth_headers.append(request.headers.get("authorization"))
        if self.queued:
            return self._response(*self.queued.pop(0))
        if request.url.path == "/price":
            return self._response(200, {"price": self.price})
        if request.url.path == "/time_series":
            step = _INTERVAL_MS[params["interval"]]
            assert params["timezone"] == "UTC" and params["order"] == "asc"
            start = max(_parse(params["start_date"]), self.history_start)
            end = min(_parse(params["end_date"]), self.server_now // step * step)
            first = -(-start // step) * step
            opens = [t for t in range(first, end + 1, step) if t not in self.missing]
            opens = opens[-int(params["outputsize"]):]
            if not opens:
                return self._response(
                    404, {"code": 404, "message": "Data not found", "status": "error"}
                )
            return self._response(
                200,
                {
                    "meta": {"symbol": params["symbol"], "interval": params["interval"]},
                    "values": [synthetic_value(t, step) for t in opens],
                    "status": "ok",
                },
            )
        return self._response(404, {"code": 404, "message": "not found", "status": "error"})

    def client(self) -> httpx.Client:
        return httpx.Client(
            base_url="https://fake-twelvedata.test", transport=httpx.MockTransport(self.handler)
        )

    def series_calls(self) -> list[dict[str, str]]:
        return [p for path, p in self.calls if path == "/time_series"]
