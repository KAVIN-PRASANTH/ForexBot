"""
Tests for Tania and Wolf multi-leg trade execution and TP1 breakeven logic.
"""
from __future__ import annotations

from unittest.mock import MagicMock, call, patch

import MetaTrader5 as mt5
import pytest

from src.meta.trader import (
    move_sl_to_breakeven_for_signal,
    place_trade,
)
from src.parsers.tania_trading import parse_signal as parse_tania
from src.parsers.wolf_trading import parse_signal as parse_wolf


def _make_mock_symbol_info(symbol="XAUUSD"):
    info = MagicMock()
    info.name = symbol
    info.order_filling_mode = mt5.ORDER_FILLING_IOC
    info.filling_mode = mt5.ORDER_FILLING_IOC
    info.point = 0.01
    info.digits = 2
    info.volume_min = 0.01
    info.volume_max = 100.0
    info.volume_step = 0.01
    return info


def _make_mock_tick(bid=4186.0, ask=4186.5):
    tick = MagicMock()
    tick.bid = bid
    tick.ask = ask
    return tick


class TestTaniaWolfExecution:
    @patch("src.meta.trader._start_tp1_monitor_thread")
    @patch("src.meta.trader._send_single_order")
    @patch("src.meta.trader.validate_entry_zone")
    @patch("src.meta.trader.current_price_for_action")
    @patch("src.meta.trader._mt5_symbol_info")
    @patch("src.meta.trader._mt5_symbol_info_tick")
    @patch("src.meta.trader._mt5_symbol_select", return_value=True)
    @patch("src.meta.trader._ensure_mt5_connection", return_value=True)
    def test_tania_places_two_trades_matching_two_tps(
        self,
        _mock_conn,
        _mock_sel,
        mock_tick,
        mock_info,
        mock_price,
        mock_entry_val,
        mock_send,
        mock_tp1_monitor,
    ):
        mock_info.return_value = _make_mock_symbol_info()
        mock_tick.return_value = _make_mock_tick(4186.0, 4186.5)
        mock_price.return_value = (4186.5, "tick.ask")

        # Mock entry zone validation
        er = MagicMock()
        er.is_valid = True
        er.order_type = MagicMock()
        er.order_type.value = "MARKET"
        er.entry_price = 4186.5
        er.price_status = "IN_ZONE"
        mock_entry_val.return_value = er

        # Order send returns success
        mock_send.return_value = (True, [10001], "log_1", 4186.5, True)

        tania_msg = """
🔔 New Signal: Gold/XAUUSD

🔷 Buy: 4185 - 4187
🔴 SL: 4179
✔️ TP1: 4193
✔️ TP2: 4206
        """
        signal = parse_tania(tania_msg)
        assert signal is not None
        signal["trade_group_magic"] = 9000001

        res = place_trade(signal)
        assert res.ok is True

        # Exactly 2 legs placed according to 2 TPs
        assert mock_send.call_count == 2
        # Check TPs passed to _send_single_order: arg 3 is sl, arg 4 is tp
        call_leg1 = mock_send.call_args_list[0]
        call_leg2 = mock_send.call_args_list[1]
        assert call_leg1[0][3] == 4193.0  # Leg 1 TP
        assert call_leg2[0][3] == 4206.0  # Leg 2 TP

        # TP1 monitor started with TP1 = 4193.0
        mock_tp1_monitor.assert_called_once()
        assert mock_tp1_monitor.call_args[0][1] == 4193.0

    @patch("src.meta.trader._start_tp1_monitor_thread")
    @patch("src.meta.trader._send_single_order")
    @patch("src.meta.trader.validate_entry_zone")
    @patch("src.meta.trader.current_price_for_action")
    @patch("src.meta.trader._mt5_symbol_info")
    @patch("src.meta.trader._mt5_symbol_info_tick")
    @patch("src.meta.trader._mt5_symbol_select", return_value=True)
    @patch("src.meta.trader._ensure_mt5_connection", return_value=True)
    def test_wolf_places_three_trades_matching_three_tps(
        self,
        _mock_conn,
        _mock_sel,
        mock_tick,
        mock_info,
        mock_price,
        mock_entry_val,
        mock_send,
        mock_tp1_monitor,
    ):
        mock_info.return_value = _make_mock_symbol_info()
        mock_tick.return_value = _make_mock_tick(4208.0, 4208.5)
        mock_price.return_value = (4208.5, "tick.ask")

        er = MagicMock()
        er.is_valid = True
        er.order_type = MagicMock()
        er.order_type.value = "MARKET"
        er.entry_price = 4208.5
        er.price_status = "IN_ZONE"
        mock_entry_val.return_value = er

        mock_send.return_value = (True, [20001], "log_2", 4208.5, True)

        wolf_msg = """
📊BUY#XAUUSD (GOLD) ARIUND@ 4210-4205

✅ TP¹  : 4215
✅ TP² :  4220
✅ TP³ :  4225++

❌ SL  :4198
        """
        signal = parse_wolf(wolf_msg)
        assert signal is not None
        signal["trade_group_magic"] = 10000001

        res = place_trade(signal)
        assert res.ok is True

        # Exactly 3 legs placed according to 3 TPs
        assert mock_send.call_count == 3
        assert mock_send.call_args_list[0][0][3] == 4215.0  # Leg 1 TP
        assert mock_send.call_args_list[1][0][3] == 4220.0  # Leg 2 TP
        assert mock_send.call_args_list[2][0][3] == 4225.0  # Leg 3 TP

        # TP1 monitor started with TP1 = 4215.0
        mock_tp1_monitor.assert_called_once()
        assert mock_tp1_monitor.call_args[0][1] == 4215.0

    @patch("src.meta.trader._order_send_with_retry")
    @patch("src.meta.trader._mt5_symbol_info")
    @patch("src.meta.trader._ensure_mt5_connection", return_value=True)
    @patch("src.meta.trader._mt5_positions_get")
    def test_tp1_breakeven_updates_all_trades_for_signal(
        self,
        mock_positions_get,
        _mock_conn,
        mock_symbol_info,
        mock_order_send,
    ):
        """
        When TP1 is reached, move_sl_to_breakeven_for_signal updates all open
        positions for that signal's magic number to breakeven (entry + point buffer).
        """
        magic = 10000001
        # 2 remaining open positions for Wolf signal (after leg 1 closed at TP1)
        leg2 = MagicMock(
            ticket=20002,
            magic=magic,
            symbol="XAUUSD",
            type=0,  # BUY
            price_open=4208.5,
            sl=4198.0,
            tp=4220.0,
        )
        leg3 = MagicMock(
            ticket=20003,
            magic=magic,
            symbol="XAUUSD",
            type=0,  # BUY
            price_open=4208.5,
            sl=4198.0,
            tp=4225.0,
        )
        mock_positions_get.return_value = [leg2, leg3]

        info = MagicMock()
        info.point = 0.01
        info.digits = 2
        mock_symbol_info.return_value = info

        ok_result = MagicMock(retcode=mt5.TRADE_RETCODE_DONE, comment="ok")
        mock_order_send.return_value = (ok_result, None, 1)

        move_sl_to_breakeven_for_signal("XAUUSD", magic, [20001, 20002, 20003], notify=None)

        # Both remaining legs must have SL moved to breakeven
        assert mock_order_send.call_count == 2
        for call_args in mock_order_send.call_args_list:
            req = call_args[0][0]
            assert req["action"] == mt5.TRADE_ACTION_SLTP
            # Breakeven for BUY: price_open + point = 4208.5 + 0.01 = 4208.51
            assert req["sl"] == 4208.51
