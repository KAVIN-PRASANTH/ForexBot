"""
Tests for Eliz FX Academy dual-leg trade execution:
1. Total of 2 trades executed per signal.
2. Leg 1 has Take Profit = TP1, Leg 2 has Take Profit = TP2.
3. When TP1 is reached:
   - Leg 1 hits TP1
   - Leg 2 has Stop Loss moved to Breakeven
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest
import MetaTrader5 as mt5

from src.parsers.eliz_fx_academy import (
    classify_eliz_message,
    first_tp_only,
    parse_alert_line,
    parse_full_signal,
    temp_sl_tp_for_alert,
)
from src.meta.trader import (
    apply_eliz_sl_tp,
    move_sl_to_breakeven_for_signal,
    place_trade,
)
from src.risk_management.lot_calculator import LotCalculationResult


def test_eliz_full_format_parses_two_tps() -> None:
    msg = """
    GOLD SELL 4547-4548

    TP 4541
    TP 4500

    SL 4554
    """
    signal = parse_full_signal(msg)
    assert signal is not None
    assert signal["action"] == "SELL"
    assert signal["symbol"] == "XAUUSD"
    assert signal["entry"] == 4547.0
    assert signal["sl"] == 4554.0
    assert signal["tp"] == [4541.0, 4500.0]
    assert len(signal["tp"]) == 2

    trimmed = first_tp_only(signal)
    assert trimmed["tp"] == [4541.0, 4500.0]
    assert len(trimmed["tp"]) == 2


def test_eliz_alert_line_generates_two_temp_tps() -> None:
    msg = "GOLD BUY 4521"
    signal = parse_alert_line(msg)
    assert signal is not None
    assert signal["action"] == "BUY"
    assert signal["entry"] == 4521.0
    assert signal["sl"] == 4513.0
    assert signal["tp"] == [4529.0, 4537.0]
    assert len(signal["tp"]) == 2


@patch("src.meta.trader.resolve_trade_lot", return_value=LotCalculationResult(lot_size=0.10, method="risk_based", risk_amount=100.0, actual_risk=70.0, can_place=True))
@patch("src.meta.trader._start_tp1_monitor_thread")
@patch("src.meta.trader._send_single_order")
@patch("src.meta.trader.validate_entry_zone")
@patch("src.meta.trader._mt5_positions_get", return_value=[])
@patch("src.meta.trader._mt5_symbol_info_tick")
@patch("src.meta.trader._mt5_symbol_info")
@patch("src.meta.trader._mt5_symbol_select", return_value=True)
@patch("src.meta.trader._ensure_mt5_connection", return_value=True)
def test_eliz_place_trade_executes_two_trades(
    _mock_conn,
    _mock_select,
    mock_sym_info,
    mock_tick,
    _mock_pos,
    mock_val_zone,
    mock_send_order,
    _mock_tp1_thread,
    _mock_lot,
) -> None:
    mock_info = MagicMock()
    mock_info.order_filling_mode = mt5.ORDER_FILLING_IOC
    mock_sym_info.return_value = mock_info

    tick = MagicMock()
    tick.ask = 4547.0
    tick.bid = 4546.8
    mock_tick.return_value = tick

    val_res = MagicMock()
    val_res.is_valid = True
    val_res.order_type = MagicMock(value="MARKET")
    val_res.entry_price = 4547.0
    val_res.price_status = "IN_ZONE"
    mock_val_zone.return_value = val_res

    mock_send_order.side_effect = [
        (True, [10001], "log_1", 4547.0, True),
        (True, [10002], "log_2", 4547.0, True),
    ]

    msg = """
    GOLD SELL 4547-4548

    TP 4541
    TP 4500

    SL 4554
    """
    signal = parse_full_signal(msg)
    assert signal is not None
    signal["trade_group_magic"] = 8_001_234
    signal["channel_name"] = "Eliz FX Academy"

    result = place_trade(signal)
    assert result.ok is True
    # Exactly 2 orders sent (Leg 1 with TP1, Leg 2 with TP2)
    assert mock_send_order.call_count == 2

    # Verify Leg 1 args: TP 4541.0
    leg1_call = mock_send_order.call_args_list[0]
    assert leg1_call.args[3] == 4541.0  # leg_tp
    assert leg1_call.args[10] == "Leg1/2"

    # Verify Leg 2 args: TP 4500.0
    leg2_call = mock_send_order.call_args_list[1]
    assert leg2_call.args[3] == 4500.0  # leg_tp
    assert leg2_call.args[10] == "Leg2/2"


@patch("src.meta.trader._start_tp1_monitor_thread")
@patch("src.meta.trader._order_send_with_retry")
@patch("src.meta.trader._mt5_positions_get")
@patch("src.meta.trader._mt5_orders_get", return_value=[])
@patch("src.meta.trader._mt5_symbol_select", return_value=True)
@patch("src.meta.trader._ensure_mt5_connection", return_value=True)
def test_eliz_full_format_updates_both_legs_sl_tp(
    _mock_conn,
    _mock_select,
    _mock_orders,
    mock_pos_get,
    mock_order_send,
    _mock_tp1_thread,
) -> None:
    # 2 alert positions open on MT5
    pos1 = MagicMock()
    pos1.ticket = 20001
    pos1.magic = 8_001_234
    pos1.symbol = "XAUUSD"
    pos1.type = 1  # SELL
    pos1.price_open = 4521.0
    pos1.sl = 4529.0
    pos1.tp = 4513.0  # temp TP1

    pos2 = MagicMock()
    pos2.ticket = 20002
    pos2.magic = 8_001_234
    pos2.symbol = "XAUUSD"
    pos2.type = 1  # SELL
    pos2.price_open = 4521.0
    pos2.sl = 4529.0
    pos2.tp = 4505.0  # temp TP2

    mock_pos_get.return_value = [pos1, pos2]

    ok_res = MagicMock()
    ok_res.retcode = mt5.TRADE_RETCODE_DONE
    mock_order_send.return_value = (ok_res, None, 1)

    result = apply_eliz_sl_tp(
        8_001_234,
        symbol="XAUUSD",
        action="SELL",
        sl=4528.0,
        tp=[4515.0, 4490.0],
    )
    assert result["updated"] == 2
    assert mock_order_send.call_count == 2

    # Check request for Leg 1 (ticket 20001) -> SL 4528.0, TP 4515.0
    req1 = mock_order_send.call_args_list[0][0][0]
    assert req1["position"] == 20001
    assert req1["sl"] == 4528.0
    assert req1["tp"] == 4515.0

    # Check request for Leg 2 (ticket 20002) -> SL 4528.0, TP 4490.0
    req2 = mock_order_send.call_args_list[1][0][0]
    assert req2["position"] == 20002
    assert req2["sl"] == 4528.0
    assert req2["tp"] == 4490.0


@patch("src.meta.trader._order_send_with_retry")
@patch("src.meta.trader._mt5_symbol_info")
@patch("src.meta.trader._ensure_mt5_connection", return_value=True)
@patch("src.meta.trader._mt5_positions_get")
def test_eliz_breakeven_set_for_second_trade_when_tp1_reached(
    mock_positions_get,
    _mock_conn,
    mock_symbol_info,
    mock_send,
) -> None:
    # When TP1 is hit, Leg 1 closed at TP1, only Leg 2 remains open
    leg2 = MagicMock()
    leg2.ticket = 20002
    leg2.magic = 8222333
    leg2.symbol = "XAUUSD"
    leg2.type = 1  # SELL
    leg2.price_open = 4521.0
    leg2.sl = 4528.0
    leg2.tp = 4490.0  # TP2

    mock_positions_get.return_value = [leg2]

    sym_info = MagicMock()
    sym_info.point = 0.01
    sym_info.digits = 2
    mock_symbol_info.return_value = sym_info

    ok_res = MagicMock(retcode=mt5.TRADE_RETCODE_DONE, comment="ok")
    mock_send.return_value = (ok_res, None, 1)

    move_sl_to_breakeven_for_signal(
        "XAUUSD",
        8222333,
        [20001, 20002],
        notify=None,
    )

    # Leg 2 SL moved to breakeven: for SELL, open_price (4521.0) - point (0.01) = 4520.99
    assert mock_send.call_count == 1
    req = mock_send.call_args[0][0]
    assert req["position"] == 20002
    assert req["sl"] == 4520.99
    assert req["tp"] == 4490.0  # TP2 is untouched
