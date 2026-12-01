"""Step 2.1: MARKET orders without a stated entry, and resolve_market_entry."""

from decimal import Decimal

import pytest

from app.signals.parser import parse_signal, resolve_market_entry

D = Decimal
GOLD = "Buy/Long Gold, Market order, Lot: 0.1, SL: 3585"


def codes(issues) -> set[str]:
    return {i.code for i in issues}


def test_user_gold_market_order_is_complete_and_pending() -> None:
    r = parse_signal(GOLD)
    assert r.errors == []
    assert r.complete is True
    assert (r.direction, r.order_type) == ("BUY", "MARKET")
    assert r.instrument.symbol == "XAUUSD"
    assert (r.lot_size, r.stop_loss) == (D("0.1"), D("3585"))
    assert r.entry is None
    assert r.entry_source == "market_pending"
    assert r.entry_resolved_price is None
    # Nothing price-dependent is computed yet.
    assert r.risk_points is None and r.risk_usd is None
    notes = {n.code: n.message for n in r.notes}
    assert notes["market_entry_pending"] == (
        "Market order: entry will be the live market price when analysed."
    )
    assert "quoted entry" not in " ".join(notes.values())
    assert notes["missing_take_profit"].startswith("No take-profit given. You'll choose your own exit")
    assert r.warnings == []


def test_sell_market_without_entry() -> None:
    r = parse_signal("SELL BTCUSD now SL 62000 lot 0.5")
    assert r.errors == []
    assert r.complete is True
    assert r.order_type == "MARKET"
    assert r.entry_source == "market_pending"


@pytest.mark.parametrize("text", ["BUY LIMIT XAUUSD SL 3585 lot 0.1", "SELL STOP BTCUSD SL 62000 lot 1"])
def test_stop_and_limit_orders_still_require_an_entry(text: str) -> None:
    r = parse_signal(text)
    assert "missing_entry" in codes(r.errors)
    assert r.entry_source is None
    assert r.complete is False
    message = next(e.message for e in r.errors if e.code == "missing_entry")
    assert "order needs one" in message


def test_market_order_with_stated_entry_keeps_stated_behaviour() -> None:
    r = parse_signal("XAUUSD buy now @ 2650 SL 2640 TP 2670 lot 0.1")
    assert r.entry_source == "stated"
    assert r.entry == D("2650")
    assert r.risk_usd == D("100")
    assert r.complete is True
    note = next(n.message for n in r.notes if n.code == "market_order_assumed")
    assert "compared with the live price" in note
    assert "market_entry_pending" not in codes(r.notes)


def test_resolve_buy_with_price_above_sl() -> None:
    r = resolve_market_entry(parse_signal(GOLD), D("3600.50"))
    assert r.entry == D("3600.50")
    assert r.entry_resolved_price == D("3600.50")
    assert r.entry_source == "market_pending"
    assert r.errors == []
    assert r.complete is True
    # 15.50 points x 0.1 lot x 100 oz = 155.00 USD
    assert r.risk_points == D("15.50")
    assert r.risk_usd == D("155.00")


def test_resolve_buy_with_price_below_sl_is_an_error() -> None:
    r = resolve_market_entry(parse_signal(GOLD), D("3580"))
    assert "stop_loss_wrong_side" in codes(r.errors)
    message = next(e.message for e in r.errors if e.code == "stop_loss_wrong_side")
    # Numbers use the parser's usual thousands separators, as in all other messages.
    assert message.startswith("SL 3,585 is above the live price 3,580 for a BUY")
    assert r.risk_points is None and r.risk_usd is None
    assert r.complete is False


def test_resolve_sell_both_sides() -> None:
    parsed = parse_signal("SELL BTCUSD market SL 62000 TP 59000 lot 0.5")
    ok = resolve_market_entry(parsed, D("60600"))
    # 1400 points x 0.5 lot x 1 = 700 USD; TP reward 1600 x 0.5 = 800, R:R 1.14
    assert ok.errors == []
    assert ok.risk_usd == D("700.00")
    assert ok.take_profits[0].reward_usd == D("800.00")
    assert ok.take_profits[0].risk_reward == D("1.14")

    bad = resolve_market_entry(parsed, D("62500"))
    assert "stop_loss_wrong_side" in codes(bad.errors)
    assert "is below the live price" in bad.errors[0].message
    assert bad.risk_usd is None


def test_resolve_flags_tp_on_wrong_side_of_live_price() -> None:
    parsed = parse_signal("BUY XAUUSD now SL 3585 TP 3610 lot 0.1")
    r = resolve_market_entry(parsed, D("3615"))
    assert "take_profit_wrong_side" in codes(r.errors)
    assert "the live price" in r.errors[0].message


def test_resolve_is_pure_and_idempotent() -> None:
    parsed = parse_signal(GOLD)
    first = resolve_market_entry(parsed, D("3580"))
    # The original is untouched...
    assert parsed.entry is None and parsed.errors == [] and parsed.complete is True
    # ...and resolving again with a valid price clears the earlier side error.
    again = resolve_market_entry(first, D("3600"))
    assert again.errors == []
    assert again.risk_usd == D("150.00")


def test_resolve_rejects_stated_signals_and_bad_prices() -> None:
    with pytest.raises(ValueError, match="market_pending"):
        resolve_market_entry(parse_signal("BUY XAUUSD @ 2650 SL 2640 lot 0.1"), D("2655"))
    with pytest.raises(ValueError, match="positive"):
        resolve_market_entry(parse_signal(GOLD), D("0"))
