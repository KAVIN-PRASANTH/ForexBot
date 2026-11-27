from src.parsers.channel_manager import get_parser_for_channel
from src.parsers.eliz_fx_academy import (
    ELIZ_ALERT_FIXED_LOT,
    alert_entry_matches_full,
    alert_zone_for_single_price,
    classify_eliz_message,
    eliz_second_tp,
    first_tp_only,
    parse_alert_line,
    parse_full_signal,
    parse_signal,
    temp_sl_tp_for_alert,
    validate_eliz_signal,
)
from src.parsers.eliz_pending import (
    clear_chat,
    find_eliz_full_update_target,
    find_matching_pending,
    register_pending,
)
from src.risk_management.validator import validate_signal

CHAT_ID = -1002340964636


SELL_SIGNAL = """
GOLD SELL 4547-4548

TP 4541
TP 4500

SL 4554

M5 Reason:
- resistance supply zone shows rejection
- bearish candle closes below zone
"""


BUY_SIGNAL = """
GOLD BUY 4547-4548

TP 4555
TP 4568

SL 4540
"""

ALERT_LINE = "GOLD SELL 4521"

FULL_AFTER_ALERT = """
GOLD SELL 4521-4522

TP 4515
TP 4490

SL 4528
"""


def test_parse_eliz_sell_uses_low_range_edge_as_exact_entry() -> None:
    signal = parse_full_signal(SELL_SIGNAL)

    assert signal == {
        "action": "SELL",
        "symbol": "XAUUSD",
        "entry": 4547.0,
        "entry_min": 4547.0,
        "entry_max": 4547.0,
        "entry_quote_first": 4547.0,
        "entry_quote_second": 4548.0,
        "sl": 4554.0,
        "tp": [4541.0, 4500.0],
        "source": "ELIZFXACADEMY",
        "eliz_phase": "full",
    }
    result = validate_signal(signal)
    assert result.is_valid, result.errors


def test_parse_eliz_buy_uses_high_range_edge_as_exact_entry() -> None:
    signal = parse_full_signal(BUY_SIGNAL)

    assert signal == {
        "action": "BUY",
        "symbol": "XAUUSD",
        "entry": 4548.0,
        "entry_min": 4548.0,
        "entry_max": 4548.0,
        "entry_quote_first": 4547.0,
        "entry_quote_second": 4548.0,
        "sl": 4540.0,
        "tp": [4555.0, 4568.0],
        "source": "ELIZFXACADEMY",
        "eliz_phase": "full",
    }
    result = validate_signal(signal)
    assert result.is_valid, result.errors


def test_parse_eliz_full_signal_ignores_telegram_markdown_noise() -> None:
    signal = parse_full_signal("**GOLD BUY ****4474-4475**** TP 4481 TP 4510 SL 4468**")

    assert signal is not None
    assert signal["action"] == "BUY"
    assert signal["symbol"] == "XAUUSD"
    assert signal["entry"] == 4475.0
    assert signal["sl"] == 4468.0
    assert signal["tp"] == [4481.0, 4510.0]


def test_parse_eliz_full_inline_single_line_with_markdown() -> None:
    signal = parse_full_signal("**GOLD SELL 4519-4520 TP 4505 TP 4504 SL 4525**")

    assert signal is not None
    assert signal["action"] == "SELL"
    assert signal["entry"] == 4519.0
    assert signal["sl"] == 4525.0
    assert signal["tp"] == [4505.0, 4504.0]


def test_parse_eliz_rejects_wrong_direction_levels() -> None:
    bad_signal = SELL_SIGNAL.replace("SL 4554", "SL 4540")

    assert parse_full_signal(bad_signal) is None
    assert classify_eliz_message("**GOLD SELL 4519-4520 TP 4505 TP 4504 SL 4515**") is None


def test_validate_eliz_signal_rejects_entry_sl_distance_above_ten_points() -> None:
    signal = parse_full_signal("GOLD BUY 4474-4475 TP 4481 TP 4510 SL 4463")
    assert signal is not None

    result = validate_eliz_signal(signal)
    assert not result.is_valid
    assert any("Entry/SL distance too wide" in err for err in result.errors)


def test_eliz_parser_is_registered_by_peer_id() -> None:
    parser = get_parser_for_channel(-1002340964636)

    assert parser is parse_signal


def test_eliz_parser_is_registered_for_collective_test_channel() -> None:
    parser = get_parser_for_channel("Eliz FX Academy")

    assert parser is parse_signal


def test_parse_alert_line_range_buy_uses_direct_zone() -> None:
    signal = parse_alert_line("GOLD BUY 4582-4583")

    assert signal is not None
    assert signal["action"] == "BUY"
    assert signal["symbol"] == "XAUUSD"
    assert signal["entry"] == 4583.0
    assert signal["entry_min"] == 4583.0
    assert signal["entry_max"] == 4583.0
    assert signal["entry_check_min"] == 4582.0
    assert signal["entry_check_max"] == 4583.0
    assert signal["entry_quote_first"] == 4582.0
    assert signal["entry_quote_second"] == 4583.0
    assert signal["eliz_awaiting_levels"] is True
    assert signal["sl"] == 4575.0
    assert signal["tp"] == [4591.0, 4599.0]


def test_parse_alert_line_range_sell_uses_direct_zone() -> None:
    signal = parse_alert_line("GOLD SELL 4547-4548")

    assert signal is not None
    assert signal["action"] == "SELL"
    assert signal["entry"] == 4547.0
    assert signal["entry_check_min"] == 4547.0
    assert signal["entry_check_max"] == 4548.0
    assert signal["sl"] == 4555.0
    assert signal["tp"] == [4539.0, 4531.0]


def test_parse_alert_line_range_decimal_prices_are_rounded() -> None:
    signal = parse_alert_line("gold buy 4488.45-4489.12")

    assert signal is not None
    assert signal["entry"] == 4489.12
    assert signal["entry_check_min"] == 4488.45
    assert signal["entry_check_max"] == 4489.12
    assert signal["sl"] == 4481.12
    assert signal["tp"] == [4497.12, 4505.12]


def test_classify_range_alert_line() -> None:
    classified = classify_eliz_message("GOLD BUY 4582-4583")
    assert classified is not None
    assert classified["kind"] == "alert"
    assert classified["entry_check_min"] == 4582.0
    assert classified["entry_check_max"] == 4583.0


def test_parse_alert_line_single_price() -> None:
    signal = parse_alert_line(ALERT_LINE)

    assert signal is not None
    assert signal["action"] == "SELL"
    assert signal["symbol"] == "XAUUSD"
    assert signal["entry"] == 4521.0
    assert signal["entry_min"] == 4521.0
    assert signal["entry_max"] == 4521.0
    assert signal["entry_check_min"] == 4520.0
    assert signal["entry_check_max"] == 4521.0
    assert signal["eliz_awaiting_levels"] is True
    assert signal["eliz_temp_sl_tp"] is True
    assert signal["sl"] == 4529.0
    assert signal["tp"] == [4513.0, 4505.0]
    assert signal["lot_size"] == ELIZ_ALERT_FIXED_LOT


def test_parse_alert_line_accepts_noisy_action_word() -> None:
    signal = parse_alert_line("**gold forbuyyyyy 4521**")

    assert signal is not None
    assert signal["action"] == "BUY"
    assert signal["symbol"] == "XAUUSD"
    assert signal["entry"] == 4521.0


def test_parse_alert_line_decimal_buy_creates_one_point_zone() -> None:
    signal = parse_alert_line("gold buy 4488.45")

    assert signal is not None
    assert signal["action"] == "BUY"
    assert signal["entry"] == 4488.45
    assert signal["entry_min"] == 4488.45
    assert signal["entry_max"] == 4488.45
    assert signal["entry_check_min"] == 4488.45
    assert signal["entry_check_max"] == 4489.45
    assert signal["entry_quote_first"] == 4488.45
    assert signal["entry_quote_second"] == 4488.45
    assert signal["sl"] == 4480.45
    assert signal["tp"] == [4496.45, 4504.45]


def test_alert_zone_for_single_price_extends_one_point_from_alert() -> None:
    assert alert_zone_for_single_price("BUY", 4488.45) == (4488.45, 4489.45)
    assert alert_zone_for_single_price("SELL", 4488.45) == (4487.45, 4488.45)


def test_temp_sl_tp_buy_one_to_one() -> None:
    sl, tp = temp_sl_tp_for_alert("BUY", 4521.0)
    assert sl == 4513.0
    assert tp == [4529.0, 4537.0]


def test_classify_alert_vs_full() -> None:
    assert classify_eliz_message(ALERT_LINE)["kind"] == "alert"
    full = classify_eliz_message(FULL_AFTER_ALERT)
    assert full["kind"] == "full"
    assert full["tp"] == [4515.0, 4490.0]


def test_alert_entry_matches_full_range() -> None:
    full = parse_full_signal(FULL_AFTER_ALERT)
    assert full is not None
    assert alert_entry_matches_full(4521.0, full)
    assert not alert_entry_matches_full(4523.0, full)


def test_eliz_second_tp_only_when_two_stored() -> None:
    full = parse_full_signal(FULL_AFTER_ALERT)
    assert full is not None
    assert full["tp"] == [4515.0, 4490.0]
    assert eliz_second_tp(full) == 4490.0
    assert eliz_second_tp({"tp": [4515.0]}) is None


def test_first_tp_only_keeps_single_target() -> None:
    full = parse_full_signal(FULL_AFTER_ALERT)
    assert full is not None
    trimmed = first_tp_only(full)
    assert trimmed["tp"] == [4515.0, 4490.0]
    assert "eliz_tp2_unfilled_cancel" not in trimmed


def test_find_eliz_full_update_target_uses_open_trade_in_range(monkeypatch) -> None:
    clear_chat(CHAT_ID)
    full = parse_full_signal("GOLD BUY 4474-4475 TP 4481 TP 4510 SL 4468")
    assert full is not None
    full["symbol"] = "GOLD.i#"

    monkeypatch.setattr(
        "src.meta.trader.find_eliz_trade_magic_in_entry_range",
        lambda symbol, action, low, high: 8_999_001,
    )

    target = find_eliz_full_update_target(CHAT_ID, full)
    assert target is not None
    assert target.trade_magic == 8_999_001
    assert "open Eliz trade" in target.reason


def test_find_eliz_full_update_target_no_match_outside_range(monkeypatch) -> None:
    clear_chat(CHAT_ID)
    register_pending(
        chat_id=CHAT_ID,
        symbol="GOLD.i#",
        action="BUY",
        entry=4475.0,
        trade_magic=8_123_456,
    )
    full = parse_full_signal("GOLD BUY 4476-4477 TP 4481 TP 4510 SL 4468")
    assert full is not None
    full["symbol"] = "GOLD.i#"

    monkeypatch.setattr(
        "src.meta.trader.find_eliz_trade_magic_in_entry_range",
        lambda *args, **kwargs: None,
    )

    target = find_eliz_full_update_target(CHAT_ID, full)
    assert target is None


def test_running_pips_profit_is_not_trade_signal() -> None:
    from src.parsers.eliz_fx_academy import is_eliz_status_or_recap_message

    msg = "GOLD BUY RUNNING 260 Pips Profit"
    assert is_eliz_status_or_recap_message(msg)
    assert classify_eliz_message(msg) is None
    assert parse_alert_line(msg) is None


def test_vip_gold_buy_limit_range_alert() -> None:
    from src.parsers.eliz_fx_academy import message_has_explicit_limit_order

    msg = "GOLD BUY LIMIT 4453-4454"
    assert message_has_explicit_limit_order(msg)
    classified = classify_eliz_message(msg)
    assert classified is not None
    assert classified.get("eliz_explicit_limit") is True
    signal = parse_alert_line(msg)
    assert signal is not None
    assert signal["action"] == "BUY"
    assert signal["symbol"] == "XAUUSD"
    assert signal["entry"] == 4454.0
    assert signal["entry_check_min"] == 4453.0
    assert signal["entry_check_max"] == 4454.0


def test_gold_buy_without_limit_keyword_no_explicit_flag() -> None:
    from src.parsers.eliz_fx_academy import message_has_explicit_limit_order

    msg = "GOLD BUY 4453-4454"
    assert not message_has_explicit_limit_order(msg)
    classified = classify_eliz_message(msg)
    assert classified is not None
    assert not classified.get("eliz_explicit_limit")


def test_vip_buying_area_with_sl_alert() -> None:
    msg = "Buying area 4453-4454\nSL 4447"
    signal = parse_alert_line(msg)
    assert signal is not None
    assert signal["action"] == "BUY"
    assert signal["entry"] == 4454.0
    assert signal["sl"] == 4447.0
    assert signal["eliz_temp_sl_tp"] is False
    classified = classify_eliz_message(msg)
    assert classified is not None
    assert classified["kind"] == "alert"


def test_pending_store_matches_full_format() -> None:
    register_pending(
        chat_id=-1002340964636,
        symbol="XAUUSD",
        action="SELL",
        entry=4521.0,
        trade_magic=8_000_123,
    )
    full = parse_full_signal(FULL_AFTER_ALERT)
    assert full is not None
    pending = find_matching_pending(-1002340964636, full)
    assert pending is not None
    assert pending.trade_magic == 8_000_123
