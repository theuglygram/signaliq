import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(Settings()))


def test_parse_endpoint_returns_parsed_signal(client: TestClient) -> None:
    text = "Sell stop order / Lot size: 0.5 / BTC/USD / Entry: 58000 / SL: 59400"
    response = client.post("/signals/parse", json={"text": text})
    assert response.status_code == 200
    body = response.json()
    assert body["order_type"] == "SELL_STOP"
    assert body["instrument"]["symbol"] == "BTCUSD"
    assert body["instrument"]["contract_size_assumed"] is True
    assert body["risk_points"] == 1400
    assert body["risk_usd"] == 700
    assert body["complete"] is True


def test_parse_endpoint_reports_errors_with_200(client: TestClient) -> None:
    response = client.post("/signals/parse", json={"text": "hello world"})
    assert response.status_code == 200
    body = response.json()
    assert body["complete"] is False
    assert any(e["code"] == "missing_direction" for e in body["errors"])


@pytest.mark.parametrize("text", ["", "   \n\t "])
def test_parse_endpoint_rejects_empty_text(client: TestClient, text: str) -> None:
    response = client.post("/signals/parse", json={"text": text})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"][0]["loc"] == ["body", "text"]
    assert "empty" in error["details"][0]["msg"]


def test_parse_endpoint_rejects_text_over_2000_chars(client: TestClient) -> None:
    response = client.post("/signals/parse", json={"text": "x" * 2001})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"][0]["type"] == "string_too_long"


def test_parse_endpoint_accepts_exactly_2000_chars(client: TestClient) -> None:
    response = client.post("/signals/parse", json={"text": "x" * 2000})
    assert response.status_code == 200


def test_parse_endpoint_requires_text_field(client: TestClient) -> None:
    response = client.post("/signals/parse", json={})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
