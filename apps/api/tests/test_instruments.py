from decimal import Decimal

import pytest

from app.instruments import INSTRUMENTS, find_instruments, lookup_instrument


@pytest.mark.parametrize(
    ("name", "symbol"),
    [
        ("BTC/USD", "BTCUSD"),
        ("btc-usd", "BTCUSD"),
        (" btc / usdt ", "BTCUSD"),
        ("Bitcoin", "BTCUSD"),
        ("eth usd", "ETHUSD"),
        ("Ethereum", "ETHUSD"),
        ("eur/usd", "EURUSD"),
        ("Euro", "EURUSD"),
        ("Gold", "XAUUSD"),
        ("xau-usd", "XAUUSD"),
        ("SILVER", "XAGUSD"),
        ("xag", "XAGUSD"),
    ],
)
def test_lookup_is_case_and_separator_tolerant(name: str, symbol: str) -> None:
    inst = lookup_instrument(name)
    assert inst is not None
    assert inst.symbol == symbol


def test_lookup_unknown_returns_none() -> None:
    assert lookup_instrument("DOGEUSD") is None


def test_contract_sizes_are_marked_assumed() -> None:
    sizes = {i.symbol: i.contract_size for i in INSTRUMENTS}
    assert sizes == {
        "BTCUSD": Decimal(1),
        "ETHUSD": Decimal(1),
        "EURUSD": Decimal(100000),
        "GBPUSD": Decimal(100000),
        "XAUUSD": Decimal(100),
        "XAGUSD": Decimal(5000),
    }
    assert all(i.contract_size_assumed for i in INSTRUMENTS)


def test_find_in_free_text() -> None:
    hits = find_instruments("selling some xau - usd today")
    assert {inst.symbol for inst, _, _ in hits} == {"XAUUSD"}


def test_find_does_not_match_inside_words() -> None:
    # "ETH" inside "METHOD" and "EURO" inside "EUROPE" must not match.
    assert find_instruments("a new method for europe") == []
