"""Tests for My Billion \"close the trade at\" SL trail messages."""
from __future__ import annotations

from src.parsers.my_billion_forex import (
    is_my_billion_close_trade_message,
    parse_close_trade,
    parse_trade_header_context,
    validate_close_sl_update,
)


CLOSE_MSG = "***Everyone Close The Trade At 4496.00*** 💠"

REPLY_SIGNAL = "#XAUUSD | Buy 4497.00 Target 1 : 4502.00"


def test_close_trade_message_detected() -> None:
    assert is_my_billion_close_trade_message(CLOSE_MSG)


def test_parse_close_trade_price() -> None:
    parsed = parse_close_trade(CLOSE_MSG)
    assert parsed is not None
    assert parsed["new_sl"] == 4496.0


def test_parse_header_from_reply_context() -> None:
    ctx = parse_trade_header_context(REPLY_SIGNAL)
    assert ctx == {"symbol": "XAUUSD", "action": "BUY"}


def test_validate_buy_close_sl_ok() -> None:
    v = validate_close_sl_update("BUY", 4496.0, 4492.0, 4498.0)
    assert v.ok


def test_validate_buy_close_sl_rejects_below_current() -> None:
    v = validate_close_sl_update("BUY", 4490.0, 4492.0, 4498.0)
    assert not v.ok
    assert "above current SL" in v.reason


def test_validate_buy_close_sl_rejects_market_not_above_new_sl() -> None:
    v = validate_close_sl_update("BUY", 4496.0, 4492.0, 4495.0)
    assert not v.ok
    assert "above new SL" in v.reason


def test_validate_sell_close_sl_ok() -> None:
    v = validate_close_sl_update("SELL", 4480.0, 4490.0, 4475.0)
    assert v.ok


def test_validate_sell_close_sl_rejects_wrong_direction() -> None:
    v = validate_close_sl_update("SELL", 4495.0, 4490.0, 4475.0)
    assert not v.ok
    assert "below current SL" in v.reason
