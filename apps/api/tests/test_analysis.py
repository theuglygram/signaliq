"""Setup-check and /signals/analyze tests on SYNTHETIC TEST FIXTURE markets only."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.analysis.models import DISCLAIMER
from app.analysis.service import analyze_text
from app.config import Settings
from app.main import create_app
from app.market.errors import MarketNotConnectedError
from tests.synthetic_market import synthetic_service


def checks(report) -> dict:
    return {c.id: c for c in report.checks}


@pytest.fixture
def up(tmp_path: Path):
    return synthetic_service(tmp_path, "up")


@pytest.fixture
def rng(tmp_path: Path):
    return synthetic_service(tmp_path, "range")


def live(service) -> float:
    return float(service.provider.get_latest_price("BTCUSD").price)


def ref_atr(service) -> float:
    report = analyze_text(f"BUY BTCUSD now SL {live(service) - 300:.2f} lot 1", service)
    return report.levels.reference_atr


# -- order validity vs live price ------------------------------------------------------


@pytest.mark.parametrize(
    ("order", "entry_offset", "sl_offset", "status"),
    [
        ("SELL STOP", -500, +300, "good"),  # below price: valid
        ("SELL STOP", +500, +900, "bad"),  # above price: invalid
        ("BUY STOP", +500, -300, "good"),
        ("BUY STOP", -500, -900, "bad"),
        ("SELL LIMIT", +500, +900, "good"),
        ("SELL LIMIT", -500, +300, "bad"),
        ("BUY LIMIT", -500, -900, "good"),
        ("BUY LIMIT", +500, -300, "bad"),
    ],
)
def test_order_validity_vs_live_price(up, order, entry_offset, sl_offset, status) -> None:
    p = live(up)
    text = f"{order} BTCUSD entry {p + entry_offset:.2f} SL {p + entry_offset + sl_offset:.2f} lot 1"
    report = analyze_text(text, up)
    assert report.analyzed
    check = checks(report)["order_validity"]
    assert check.status == status, check.message
    if status == "bad":
        assert "must be" in check.message and "Did the signal mean" in check.message


def test_market_order_is_resolved_to_live_price(up) -> None:
    p = live(up)
    report = analyze_text(f"BUY BTCUSD now SL {p - 1000:.2f} lot 0.1", up)
    s = report.parsed
    assert s.entry_source == "market_pending"
    assert float(s.entry) == pytest.approx(p)
    assert float(s.entry_resolved_price) == pytest.approx(p)
    assert float(s.risk_usd) == pytest.approx(100.0)  # 1000 points x 0.1 x 1
    assert checks(report)["order_validity"].status == "info"
    assert report.price.value == pytest.approx(p)


def test_market_order_with_sl_on_wrong_side_of_live_price(up) -> None:
    p = live(up)
    report = analyze_text(f"BUY BTCUSD now SL {p + 500:.2f} lot 0.1", up)
    check = checks(report)["order_validity"]
    assert check.status == "bad"
    assert "is above the live price" in check.message
    assert checks(report)["risk"].status == "caution"


def test_market_order_with_far_stated_entry(up) -> None:
    p = live(up)
    report = analyze_text(f"BUY BTCUSD now @ {p - 400:.2f} SL {p - 900:.2f} lot 1", up)
    check = checks(report)["order_validity"]
    assert check.status == "caution"
    assert "fills at the live price" in check.message


# -- trend, SL, levels ---------------------------------------------------------------


def test_sell_in_uptrend_is_flagged_against_trend(up) -> None:
    p = live(up)
    report = analyze_text(f"SELL BTCUSD now SL {p + 300:.2f} lot 1", up)
    check = checks(report)["trend_alignment"]
    assert check.status == "caution"
    assert "against the trend" in check.message
    assert check.data["alignment"] == {"M15": "against", "H1": "against", "H4": "against", "D1": "against"}


def test_buy_in_uptrend_is_with_trend(up) -> None:
    p = live(up)
    report = analyze_text(f"BUY BTCUSD now SL {p - 300:.2f} lot 1", up)
    assert checks(report)["trend_alignment"].status == "good"


def test_tight_sl_inside_noise(rng) -> None:
    p, atr = live(rng), ref_atr(rng)
    report = analyze_text(f"BUY BTCUSD now SL {p - 0.4 * atr:.2f} lot 1", rng)
    c = checks(report)
    assert c["sl_distance"].status == "caution"
    assert "Tight" in c["sl_distance"].message
    assert c["sl_distance"].data["atr"] == pytest.approx(0.4, abs=0.01)
    assert c["sl_placement"].status == "bad"
    assert "inside the noise" in c["sl_placement"].message


def test_sl_beyond_support_is_good(rng) -> None:
    # The synthetic range has a floor near 60,000 * 0.998; put the SL a bit below it.
    p = live(rng)
    floor = report_level(rng, p, "below")
    atr = ref_atr(rng)
    report = analyze_text(f"BUY BTCUSD now SL {floor - 0.5 * atr:.2f} lot 1", rng)
    check = checks(report)["sl_placement"]
    assert check.status == "good", check.message
    assert check.data["buffer_atr"] == pytest.approx(0.5, abs=0.01)


def report_level(service, p: float, side: str) -> float:
    report = analyze_text(f"BUY BTCUSD now SL {p - 300:.2f} lot 1", service)
    levels = report.levels.below if side == "below" else report.levels.above
    return max(levels, key=lambda lv: lv.touches).price


def test_support_and_resistance_detected_in_range(rng) -> None:
    p = live(rng)
    report = analyze_text(f"BUY BTCUSD now SL {p - 300:.2f} lot 1", rng)
    top = max(report.levels.above, key=lambda lv: lv.touches)
    bottom = max(report.levels.below, key=lambda lv: lv.touches)
    assert top.touches >= 5 and bottom.touches >= 5
    assert top.price == pytest.approx(60_000 * 1.002, rel=5e-4)
    assert bottom.price == pytest.approx(60_000 * 0.998, rel=5e-4)
    assert set(top.timeframes) <= {"H1", "H4"}


def test_resistance_between_entry_and_tp_is_flagged(rng) -> None:
    p = live(rng)
    ceiling = report_level(rng, p, "above")
    text = f"BUY BTCUSD now SL {p - 300:.2f} TP {ceiling + 200:.2f} lot 1"
    check = checks(analyze_text(text, rng))["obstacles"]
    assert check.status == "caution"
    assert "Resistance between entry and TP1" in check.message


def test_no_obstacle_in_open_uptrend(up) -> None:
    p = live(up)
    check = checks(analyze_text(f"BUY BTCUSD now SL {p - 300:.2f} lot 1", up))["obstacles"]
    assert check.status == "good"


def test_far_pending_order_is_flagged(up) -> None:
    p, atr = live(up), ref_atr(up)
    entry = p - 5 * atr
    report = analyze_text(f"SELL STOP BTCUSD entry {entry:.2f} SL {entry + 2 * atr:.2f} lot 1", up)
    check = checks(report)["entry_distance"]
    assert check.status == "caution"
    assert check.data["atr"] == pytest.approx(5, abs=0.05)


def test_descriptive_checks_are_info_only(up) -> None:
    p = live(up)
    c = checks(analyze_text(f"BUY BTCUSD now SL {p - 300:.2f} lot 1", up))
    for check_id in ("momentum", "volatility"):
        assert c[check_id].status == "info"
    assert "RSI" in c["momentum"].message
    assert "%B" in c["volatility"].message
    assert "assumed default" in c["risk"].message


# -- data and errors --------------------------------------------------------------------


def test_insufficient_data_is_reported_not_invented(tmp_path: Path) -> None:
    # Only ~120 hours of history exist.
    service = synthetic_service(tmp_path, "up", listing_ms=None)
    service.provider.listing_ms = service.provider.now - 120 * 3_600_000
    p = live(service)
    report = analyze_text(f"BUY BTCUSD now SL {p - 300:.2f} lot 1", service)
    assert report.analyzed
    tfs = {t.timeframe: t for t in report.timeframes}
    for tf in ("H1", "H4", "D1"):
        assert tfs[tf].trend == "insufficient_data"
        assert tfs[tf].indicators.ema_slow is None
    assert tfs["D1"].candles.count <= 5
    alignment = checks(report)["trend_alignment"]
    assert "not enough data" in alignment.message


def test_parse_errors_skip_analysis(up) -> None:
    calls = up.provider.calls
    report = analyze_text("SELL STOP BTCUSD entry 58000 lot 0.5", up)  # no SL
    assert report.analyzed is False
    assert "errors" in report.reason
    assert report.checks == [] and report.price is None
    assert up.provider.calls == calls  # nothing fetched


def test_entry_range_skips_analysis(up) -> None:
    report = analyze_text("SELL STOP BTCUSD entry 57900-58100 SL 59400 lot 0.5", up)
    assert report.analyzed is False
    assert "range" in report.reason


def test_unsupported_instrument_raises_not_connected(up) -> None:
    with pytest.raises(MarketNotConnectedError) as exc:
        analyze_text("Buy/Long Gold, Market order, Lot: 0.1, SL: 3585", up)
    assert "not connected yet" in exc.value.message
    assert exc.value.details["symbol"] == "XAUUSD"
    assert exc.value.details["parsed"]["complete"] is True


# -- HTTP API -----------------------------------------------------------------------------


@pytest.fixture
def client(up) -> TestClient:
    return TestClient(create_app(Settings(), market_service=up))


def test_api_analyze_report_shape(client: TestClient, up) -> None:
    p = live(up)
    r = client.post("/signals/analyze", json={"text": f"SELL STOP BTCUSD entry {p - 500:.2f} SL {p + 300:.2f} lot 0.5"})
    assert r.status_code == 200
    body = r.json()
    assert body["analyzed"] is True
    assert body["disclaimer"] == DISCLAIMER
    assert body["price"]["source"]["caveat"]
    assert [t["timeframe"] for t in body["timeframes"]] == ["M15", "H1", "H4", "D1"]
    repro = body["reproducibility"]
    assert repro["analyzed_at"].endswith("Z")
    assert repro["config"]["sl_tight_atr"] == 1.0
    assert repro["candles"]["H1"]["count"] == 1000
    assert {c["status"] for c in body["checks"]} <= {"good", "caution", "bad", "info"}
    # Never a combined score, a "probability" or a prediction anywhere in the report.
    flat = json.dumps(body).lower()
    for word in ("probability", "score", "win_rate", "will win"):
        assert word not in flat
    # The checks section is still facts only (odds live in their own section).
    checks = json.dumps(body["checks"]).lower()
    assert "hit rate" not in checks and "\"odds" not in checks


def test_api_unsupported_instrument_error_format(client: TestClient) -> None:
    r = client.post("/signals/analyze", json={"text": "Buy Gold now SL 3585 lot 0.1"})
    assert r.status_code == 501
    error = r.json()["error"]
    assert error["code"] == "market_not_connected"
    assert error["details"]["symbol"] == "XAUUSD"
    assert error["details"]["parsed"]["instrument"]["symbol"] == "XAUUSD"


def test_api_validates_text(client: TestClient) -> None:
    r = client.post("/signals/analyze", json={"text": "  "})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"


# -- Step 5: odds and suggestions in /signals/analyze ---------------------------------------


def test_api_analyze_includes_odds_and_suggestions(client: TestClient, up) -> None:
    p = live(up)
    r = client.post(
        "/signals/analyze",
        json={"text": f"Buy BTCUSD now SL {p - 30:.2f} TP {p + 60:.2f} lot 0.5", "timeframe": "H1"},
    )
    assert r.status_code == 200
    body = r.json()
    odds = body["odds"]
    assert odds["available"] is True
    assert odds["disclaimer"] == "Historical hit rate of similar setups, not a prediction."
    assert odds["spread_note"] == "Spread and slippage not included."
    params = odds["params"]
    assert params["timeframe"] == "H1" and params["horizon_bars"] == 48
    assert params["candles"]["count"] == 10_000
    assert params["candles"]["last_open_at"].endswith("Z") and params["analyzed_at"].endswith("Z")
    assert params["stop_fill_bar_policy"] == "close_beyond_sl"
    assert "policy close_beyond_sl" in odds["policy_note"]
    b = odds["baseline"]
    assert b["ev_r"] == pytest.approx(b["ev_from_tp"] + b["ev_from_sl"] + b["ev_from_timeout"], abs=1e-9)
    assert odds["reference_target"]["label"] == "TP1"
    base = odds["baseline"]
    assert {"n", "n_eff", "hit_rate", "hit_ci", "break_even", "ev_r", "ev_usd"} <= set(base)
    assert base["n"] > 9000 and base["n_eff"] < base["n"]
    assert odds["exit_levels"][0]["label"] == "TP1"
    assert odds["verdict"]["label"] in (
        "above_break_even", "near_break_even", "below_break_even", "not_available"
    )
    assert odds["validation"]["endpoint"] == "/odds/validation/BTCUSD?timeframe=H1"
    sug = body["suggestions"]
    assert sug["available"] and sug["disclaimer"] == "Based on historical hit rates, not a prediction."
    assert sug["alternatives"][0]["kind"] == "original"
    flat = json.dumps(body).lower()
    assert "will win" not in flat and "probability of winning" not in flat


def test_api_analyze_timeframe_and_horizon(client: TestClient, up) -> None:
    p = live(up)
    text = f"Buy BTCUSD now SL {p - 30:.2f} lot 0.5"
    body = client.post("/signals/analyze", json={"text": text, "timeframe": "H4", "horizon_bars": 12}).json()
    assert body["odds"]["params"]["timeframe"] == "H4"
    assert body["odds"]["params"]["horizon_bars"] == 12
    for bad in ({"timeframe": "D1"}, {"timeframe": "h1"}, {"horizon_bars": 0}, {"horizon_bars": 501}):
        r = client.post("/signals/analyze", json={"text": text, **bad})
        assert r.status_code == 422, bad


def test_api_odds_provider_failure_keeps_the_checks(client: TestClient, up, monkeypatch) -> None:
    from app.market.errors import ProviderDailyLimitError
    from app.odds import signal as odds_signal

    def exhausted(*args, **kwargs):
        raise ProviderDailyLimitError("The daily twelvedata request budget is used up.", retry_after_s=60)

    monkeypatch.setattr(odds_signal, "replay_candles", exhausted)
    p = live(up)
    body = client.post("/signals/analyze", json={"text": f"Buy BTCUSD now SL {p - 30:.2f} lot 0.5"}).json()
    assert body["analyzed"] is True and body["checks"]
    assert body["odds"]["available"] is False
    assert body["odds"]["error_code"] == "provider_daily_limit"
    assert "budget is used up" in body["odds"]["reason"]
    assert body["suggestions"]["available"] is False


def test_api_odds_validation_endpoint(client: TestClient) -> None:
    r = client.get("/odds/validation/BTCUSD", params={"timeframe": "H1"})
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True and body["symbol"] == "BTCUSD"
    assert body["summary"].startswith("Estimate check: predicted vs realised within")
    assert {"brier", "log_loss"} <= set(body["result"]["scores"]["expanding"])
    assert client.get("/odds/validation/BTCUSD", params={"timeframe": "D1"}).status_code == 422
    assert client.get("/odds/validation/DOGEUSD").status_code == 404
