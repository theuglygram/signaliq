from decimal import Decimal

from app.signals.parser import parse_signal

D = Decimal


def codes(issues) -> set[str]:
    return {i.code for i in issues}


# -- the user's examples ------------------------------------------------------


def test_user_example_sell_stop_btc() -> None:
    r = parse_signal("Sell stop order / Lot size: 0.5 / BTC/USD / Entry: 58000 / SL: 59400")
    assert r.direction == "SELL"
    assert r.order_type == "SELL_STOP"
    assert r.instrument is not None and r.instrument.symbol == "BTCUSD"
    assert r.instrument.contract_size_assumed is True
    assert r.lot_size == D("0.5")
    assert r.entry == D("58000")
    assert r.stop_loss == D("59400")
    assert r.take_profits == []
    # 1400 points x 0.5 lot x contract size 1 = 700 USD
    assert r.risk_points == D("1400")
    assert r.risk_usd == D("700")
    assert r.errors == []
    assert r.complete is True
    assert "missing_take_profit" in codes(r.notes)


def test_claude_md_example_one_line_with_lot_suffix() -> None:
    r = parse_signal("Sell Stop, 0.5 lots, BTC/USD, entry 58000, SL 59400")
    assert (r.order_type, r.lot_size, r.entry, r.stop_loss) == (
        "SELL_STOP",
        D("0.5"),
        D("58000"),
        D("59400"),
    )
    assert r.risk_usd == D("700")
    assert r.complete


def test_uppercase_sell_stop_with_tp_computes_reward() -> None:
    r = parse_signal("SELL STOP BTCUSD ENTRY 58000 SL 59400 TP 55200 LOT 0.5")
    assert r.order_type == "SELL_STOP"
    (tp,) = r.take_profits
    assert tp.price == D("55200")
    assert tp.reward_points == D("2800")
    assert tp.reward_usd == D("1400")
    assert tp.risk_reward == D("2")


# -- order types and instruments ---------------------------------------------


def test_buy_limit_with_three_tps() -> None:
    r = parse_signal(
        "BUY LIMIT ETHUSD\nEntry: 3000\nSL: 2950\nTP1: 3050\nTP2: 3100\nTP3: 3200\nLots: 1"
    )
    assert r.direction == "BUY"
    assert r.order_type == "BUY_LIMIT"
    assert r.instrument.symbol == "ETHUSD"
    assert [t.price for t in r.take_profits] == [D("3050"), D("3100"), D("3200")]
    assert [t.index for t in r.take_profits] == [1, 2, 3]
    assert [t.risk_reward for t in r.take_profits] == [D("1"), D("2"), D("4")]
    assert r.risk_usd == D("50")
    assert r.complete


def test_gold_buy_now_is_market_with_note() -> None:
    r = parse_signal("XAUUSD buy now @ 2650 SL 2640 TP 2670")
    assert r.direction == "BUY"
    assert r.order_type == "MARKET"
    assert r.instrument.symbol == "XAUUSD"
    assert (r.entry, r.stop_loss) == (D("2650"), D("2640"))
    assert r.take_profits[0].risk_reward == D("2")
    assert "market_order_assumed" in codes(r.notes)
    # No lot size: dollar values cannot be computed, so not complete, but no error.
    assert r.risk_usd is None
    assert "missing_lot_size" in codes(r.warnings)
    assert r.errors == []
    assert r.complete is False


def test_gold_by_name_with_lot() -> None:
    r = parse_signal("Gold buy @ 2650 SL 2640 TP 2670 lot 0.1")
    assert r.instrument.symbol == "XAUUSD"
    # 10 points x 0.1 lot x 100 oz = 100 USD risk, 200 USD reward
    assert r.risk_usd == D("100")
    assert r.take_profits[0].reward_usd == D("200")
    assert r.complete


def test_silver_by_name_sell_limit() -> None:
    r = parse_signal("Silver sell limit 31.500 sl 32.000 tp 30.500 0.2 lots")
    assert r.instrument.symbol == "XAGUSD"
    assert r.order_type == "SELL_LIMIT"
    assert r.entry == D("31.5")
    # 0.5 x 0.2 x 5000 = 500 risk; 1.0 x 0.2 x 5000 = 1000 reward
    assert r.risk_usd == D("500")
    assert r.take_profits[0].reward_usd == D("1000")
    assert r.take_profits[0].risk_reward == D("2")
    assert "entry_from_position" in codes(r.notes)


def test_eurusd_five_decimals_has_no_float_artifacts() -> None:
    r = parse_signal("EUR/USD BUY STOP entry 1.08450 SL 1.08250 TP 1.08850 lot 1")
    assert r.instrument.symbol == "EURUSD"
    assert r.risk_points == D("0.002")
    assert r.risk_usd == D("200")
    assert str(r.risk_usd) == "200.00"
    assert r.take_profits[0].reward_usd == D("400")
    assert r.warnings == []
    dumped = r.model_dump(mode="json")
    assert dumped["risk_points"] == 0.002
    assert dumped["entry"] == 1.0845


def test_eurusd_too_many_decimals_warns() -> None:
    r = parse_signal("EURUSD buy limit entry 1.084505 SL 1.08250 lot 1")
    assert "extra_decimals" in codes(r.warnings)


def test_long_short_words_map_to_direction() -> None:
    r = parse_signal("LONG ETH entry 3000 SL 2900 size 2")
    assert r.direction == "BUY"
    assert r.order_type == "MARKET"


def test_stop_loss_words_are_not_read_as_sell_stop() -> None:
    r = parse_signal("BTCUSD SELL @ 58000 STOP LOSS 59400 lot 1")
    assert r.order_type == "MARKET"
    assert r.stop_loss == D("59400")


# -- formatting tolerance ----------------------------------------------------


def test_one_line_with_at_sign() -> None:
    r = parse_signal("BTCUSD SELL @ 58000 SL 59400 TP 56000 0.5 lot")
    assert (r.entry, r.stop_loss, r.lot_size) == (D("58000"), D("59400"), D("0.5"))
    assert r.complete


def test_word_at_and_optional_colons() -> None:
    r = parse_signal("Sell stop BTC at 58000 SL 59400 TP 57000 size 0.5")
    assert r.entry == D("58000")
    assert r.take_profits[0].price == D("57000")
    assert r.complete


def test_thousands_separators() -> None:
    r = parse_signal("SELL STOP BTC/USD Entry: 58,000 SL: 59,400 TP: 56,500 Lot: 0.5")
    assert (r.entry, r.stop_loss) == (D("58000"), D("59400"))
    assert r.take_profits[0].price == D("56500")
    assert r.risk_usd == D("700")


def test_emojis_and_line_breaks() -> None:
    text = "🔴 SELL STOP 🔴\n💰 BTC/USD\n📍 Entry: 58000\n🛑 SL: 59400\n🎯 TP1: 57000\nLot 0.5 🚀"
    r = parse_signal(text)
    assert r.order_type == "SELL_STOP"
    assert r.entry == D("58000")
    assert r.take_profits[0].price == D("57000")
    assert r.complete
    assert r.warnings == []


def test_mixed_case() -> None:
    r = parse_signal("sElL sToP bTc/UsD eNtRy 58000 sl 59400 lOt 0.5")
    assert r.order_type == "SELL_STOP"
    assert r.complete


def test_extra_chatter_and_take_profit_wording() -> None:
    text = (
        "Hey team! Big move coming 👀 Sell stop on Bitcoin, entry 58000, "
        "stop loss 59400, take profit 56000, lots 0.5. Good luck!"
    )
    r = parse_signal(text)
    assert r.instrument.symbol == "BTCUSD"
    assert (r.entry, r.stop_loss, r.lot_size) == (D("58000"), D("59400"), D("0.5"))
    assert r.take_profits[0].price == D("56000")
    assert r.complete


def test_target_labels_and_index_ordering() -> None:
    r = parse_signal("SELL BTCUSD entry 58000 SL 59400 Target 2: 56000 Target 1: 57000 lot 1")
    assert [t.price for t in r.take_profits] == [D("57000"), D("56000")]


# -- missing and invalid data -------------------------------------------------


def test_missing_tp_is_allowed() -> None:
    r = parse_signal("BUY BTCUSD entry 58000 SL 57000 lot 1")
    assert r.take_profits == []
    assert "missing_take_profit" in codes(r.notes)
    assert r.errors == []
    assert r.complete


def test_missing_sl_is_an_error() -> None:
    r = parse_signal("SELL STOP BTCUSD entry 58000 TP 56000 lot 0.5")
    assert "missing_stop_loss" in codes(r.errors)
    assert r.stop_loss is None
    assert r.risk_points is None and r.risk_usd is None
    assert r.complete is False


def test_missing_entry_is_an_error() -> None:
    r = parse_signal("SELL STOP BTCUSD SL 59400 lot 0.5")
    assert "missing_entry" in codes(r.errors)
    assert r.complete is False


def test_wrong_side_sl_for_sell() -> None:
    r = parse_signal("SELL STOP BTCUSD entry 58000 SL 57000 lot 0.5")
    assert "stop_loss_wrong_side" in codes(r.errors)
    msg = next(e.message for e in r.errors if e.code == "stop_loss_wrong_side")
    assert "must be above" in msg
    assert r.risk_points is None
    assert r.complete is False


def test_wrong_side_tp_for_buy() -> None:
    r = parse_signal("BUY LIMIT BTCUSD entry 58000 SL 57000 TP 57500 lot 1")
    assert "take_profit_wrong_side" in codes(r.errors)
    assert r.take_profits[0].reward_points is None


def test_entry_range_is_a_warning_not_a_midpoint() -> None:
    r = parse_signal("SELL STOP BTCUSD entry 57900-58100 SL 59400 lot 0.5")
    assert r.entry is None
    assert r.entry_range == [D("57900"), D("58100")]
    assert "entry_range" in codes(r.warnings)
    assert r.risk_points is None
    assert r.complete is False
    assert r.errors == []


def test_conflicting_sl_values() -> None:
    r = parse_signal("SELL BTCUSD entry 58000 SL 59400 SL 59500 lot 1")
    assert "conflicting_stop_loss" in codes(r.errors)
    assert r.stop_loss is None
    assert "missing_stop_loss" not in codes(r.errors)


def test_conflicting_direction() -> None:
    r = parse_signal("BUY BTCUSD entry 58000 SL 57000 SELL")
    assert "conflicting_direction" in codes(r.errors)
    assert r.direction is None


def test_conflicting_instruments() -> None:
    r = parse_signal("BUY BTCUSD and ETHUSD entry 3000 SL 2900")
    assert "conflicting_instrument" in codes(r.errors)
    assert r.instrument is None


def test_conflicting_tp_index() -> None:
    r = parse_signal("SELL BTCUSD entry 58000 SL 59400 TP1 57000 TP1 56000")
    assert "conflicting_take_profit" in codes(r.errors)


def test_unknown_instrument() -> None:
    r = parse_signal("BUY DOGEUSD entry 0.10 SL 0.09")
    assert "unsupported_instrument" in codes(r.errors)
    assert "DOGEUSD" in r.errors[0].message


def test_ambiguous_decimal_comma_is_not_guessed() -> None:
    r = parse_signal("BUY EURUSD entry 1,0845 SL 1.0800 lot 1")
    assert "ambiguous_number" in codes(r.errors)
    assert r.entry is None
    assert "missing_entry" not in codes(r.errors)


def test_unlabelled_numbers_are_reported() -> None:
    r = parse_signal("SELL BTCUSD entry 58000 SL 59400 lot 1 signal 12345")
    assert "ignored_numbers" in codes(r.warnings)
    assert "12345" in r.warnings[0].message


def test_zero_lot_is_invalid() -> None:
    r = parse_signal("SELL BTCUSD entry 58000 SL 59400 lot 0")
    assert "invalid_lot_size" in codes(r.errors)


def test_garbage_text_does_not_crash() -> None:
    for text in ["hello world", "🚀🚀🚀", "!!!@@@###", "1 2 3 4", "SL SL SL TP TP", "@" * 500]:
        r = parse_signal(text)
        assert r.complete is False
        assert r.errors


def test_garbage_reports_required_fields() -> None:
    r = parse_signal("lorem ipsum dolor sit amet")
    assert {"missing_direction", "missing_instrument", "missing_entry", "missing_stop_loss"} <= codes(
        r.errors
    )
