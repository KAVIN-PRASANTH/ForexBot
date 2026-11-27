"""
Comprehensive end-to-end tests for the Telegram event handling and MT5 execution pipeline.
Tests Tania Trading Academy, Wolf Trading VIP, multi-leg placement, and TP1 breakeven logic.
"""
from __future__ import annotations

import asyncio
import importlib
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import MetaTrader5 as mt5
import pytest

from src.config.settings import (
    TANIA_TRADING_ACADEMY_PEER_ID,
    WOLF_TRADING_VIP_PEER_ID,
)
from src.meta.trader import (
    _breakeven_price,
    move_sl_to_breakeven_for_signal,
    place_trade,
)
from src.risk_management.entry_validator import EntryZoneResult, OrderType
from src.risk_management.lot_calculator import LotCalculationResult

tg = importlib.import_module("src.telegram.client")


def _make_event(chat_id: int, text: str, message_id: int = 100, title: str = "", username: str = ""):
    return SimpleNamespace(
        chat_id=chat_id,
        chat=SimpleNamespace(
            id=chat_id,
            title=title or None,
            username=username or None,
        ),
        message=SimpleNamespace(id=message_id, text=text),
    )


def _reset_dedup(monkeypatch) -> None:
    monkeypatch.setattr(tg, "processed_message_ids", tg._BoundedDedup())
    monkeypatch.setattr(tg, "processed_signal_fingerprints", tg._TimedDedup())


class FakeFuture:
    def __init__(self, result=None):
        self._result = result

    def add_done_callback(self, callback):
        pass


class FakeExecutor:
    def __init__(self):
        self.submissions = []

    def submit(self, fn, *args, **kwargs):
        self.submissions.append((fn, args, kwargs))
        return FakeFuture()


def _mock_symbol_info(symbol="XAUUSD"):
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


def _mock_tick(bid=4186.0, ask=4186.5):
    tick = MagicMock()
    tick.bid = bid
    tick.ask = ask
    return tick


class TestEndToEndTelegramFlow:
    @pytest.mark.asyncio
    async def test_tania_trading_telegram_event_to_mt5_execution(self, monkeypatch):
        """
        End-to-end: Tania Telegram message -> handler -> parse -> validate ->
        lot sizing -> submit trade executor -> 2 legs matching 2 TPs placed.
        """
        _reset_dedup(monkeypatch)
        messages_sent = []

        async def fake_send_message(text):
            messages_sent.append(text)

        executor = FakeExecutor()
        monkeypatch.setattr(tg, "send_message", fake_send_message)
        monkeypatch.setattr(tg, "_TRADE_EXECUTOR", executor)
        monkeypatch.setattr(tg, "resolve_broker_symbol", lambda s: "XAUUSD")
        monkeypatch.setattr(
            tg,
            "validate_entry_zone",
            lambda sig: EntryZoneResult(
                is_valid=True,
                order_type=OrderType.MARKET,
                entry_price=4186.5,
                current_price=4186.5,
                price_status="IN_ZONE",
                message="ok",
                reason="ok",
            ),
        )

        monkeypatch.setattr(
            tg,
            "resolve_trade_lot",
            lambda sig, **k: LotCalculationResult(
                lot_size=0.13,
                method="risk_based",
                risk_amount=100.0,
                actual_risk=97.5,
                can_place=True,
            ),
        )

        tania_raw = """
🔔 New Signal: Gold/XAUUSD

🔷 Buy: 4185 - 4187
🔴 SL: 4179
✔️ TP1: 4193
✔️ TP2: 4206
        """

        event = _make_event(
            chat_id=TANIA_TRADING_ACADEMY_PEER_ID,
            text=tania_raw,
            message_id=501,
            title="Tania Trading Academy ☀️",
            username="TaniaTradingAcademyOfficial",
        )

        await tg.handler(event)

        # 1. Verification of trade executor submission
        assert len(executor.submissions) == 1
        fn, args, kwargs = executor.submissions[0]
        assert fn is tg._execute_approved_signal
        signal = args[0]

        # Verify parsed properties
        assert signal["symbol"] == "XAUUSD"
        assert signal["action"] == "BUY"
        assert signal["sl"] == 4179.0
        assert signal["tp"] == [4193.0, 4206.0]
        assert signal["source"] == "TANIATRADING"
        assert signal["lot_size"] == 0.13  # Risk-based lot for risk target
        assert signal["lot_method"] == "risk_based"
        assert signal["lot_target_risk_usd"] == 70.0
        assert signal["n_legs"] == 2       # 2 legs for 2 TPs

        # Verify magic number in Tania range (9_000_000 .. 9_065_535)
        magic = int(signal["trade_group_magic"])
        assert 9_000_000 <= magic < 9_065_536

        # 2. Test actual MT5 placement with this approved signal
        with patch("src.meta.trader._mt5_symbol_select", return_value=True), \
             patch("src.meta.trader._ensure_mt5_connection", return_value=True), \
             patch("src.meta.trader._mt5_symbol_info", return_value=_mock_symbol_info()), \
             patch("src.meta.trader._mt5_symbol_info_tick", return_value=_mock_tick(4186.0, 4186.5)), \
             patch("src.meta.trader.current_price_for_action", return_value=(4186.5, "tick.ask")), \
             patch("src.meta.trader.validate_entry_zone") as mock_entry_val, \
             patch("src.meta.trader.resolve_trade_lot", return_value=LotCalculationResult(lot_size=0.13, method="risk_based", risk_amount=100.0, actual_risk=97.5, can_place=True)), \
             patch("src.meta.trader._send_single_order") as mock_send, \
             patch("src.meta.trader._start_tp1_monitor_thread") as mock_monitor:

            er = MagicMock()
            er.is_valid = True
            er.order_type = MagicMock(value="MARKET")
            er.entry_price = 4186.5
            er.price_status = "IN_ZONE"
            mock_entry_val.return_value = er
            mock_send.return_value = (True, [7001], "lid1", 4186.5, True)

            result = place_trade(signal)
            assert result.ok is True

            # Exactly 2 orders placed according to 2 TPs
            assert mock_send.call_count == 2
            assert mock_send.call_args_list[0][0][3] == 4193.0  # Leg 1 TP
            assert mock_send.call_args_list[1][0][3] == 4206.0  # Leg 2 TP

            # TP1 monitor started on TP1=4193.0
            mock_monitor.assert_called_once()
            assert mock_monitor.call_args[0][1] == 4193.0

    @pytest.mark.asyncio
    async def test_wolf_trading_telegram_event_to_mt5_execution(self, monkeypatch):
        """
        End-to-end: Wolf Telegram message -> handler -> parse -> validate ->
        lot sizing -> submit trade executor -> 3 legs matching 3 TPs placed.
        """
        _reset_dedup(monkeypatch)
        messages_sent = []

        async def fake_send_message(text):
            messages_sent.append(text)

        executor = FakeExecutor()
        monkeypatch.setattr(tg, "send_message", fake_send_message)
        monkeypatch.setattr(tg, "_TRADE_EXECUTOR", executor)
        monkeypatch.setattr(tg, "resolve_broker_symbol", lambda s: "XAUUSD")
        monkeypatch.setattr(
            tg,
            "validate_entry_zone",
            lambda sig: EntryZoneResult(
                is_valid=True,
                order_type=OrderType.MARKET,
                entry_price=4208.0,
                current_price=4208.0,
                price_status="IN_ZONE",
                message="ok",
                reason="ok",
            ),
        )

        # 1. Alert only line without levels is skipped
        alert_event = _make_event(
            chat_id=WOLF_TRADING_VIP_PEER_ID,
            text="Gold buy now@4210",
            message_id=600,
            title="WOLF TRADING PREMIUM (VIP)™",
        )
        await tg.handler(alert_event)
        assert len(executor.submissions) == 0  # Ignored

        # 2. Full signal arrives
        wolf_raw = """
📊BUY#XAUUSD (GOLD) ARIUND@ 4210-4205

✅ TP¹  : 4215
✅ TP² :  4220
✅ TP³ :  4225++

❌ SL  :4198
        """

        monkeypatch.setattr(
            tg,
            "resolve_trade_lot",
            lambda sig, **k: LotCalculationResult(
                lot_size=0.10,
                method="risk_based",
                risk_amount=100.0,
                actual_risk=100.0,
                can_place=True,
            ),
        )

        full_event = _make_event(
            chat_id=WOLF_TRADING_VIP_PEER_ID,
            text=wolf_raw,
            message_id=601,
            title="WOLF TRADING PREMIUM (VIP)™",
        )
        await tg.handler(full_event)

        assert len(executor.submissions) == 1
        fn, args, kwargs = executor.submissions[0]
        assert fn is tg._execute_approved_signal
        signal = args[0]

        assert signal["symbol"] == "XAUUSD"
        assert signal["action"] == "BUY"
        assert signal["sl"] == 4198.0
        assert signal["tp"] == [4215.0, 4220.0, 4225.0]
        assert signal["source"] == "WOLFTRADING"
        assert signal["lot_size"] == 0.10  # Risk-based lot for risk target
        assert signal["lot_method"] == "risk_based"
        assert signal["lot_target_risk_usd"] == 70.0
        assert signal["n_legs"] == 3       # 3 legs for 3 TPs

        magic = int(signal["trade_group_magic"])
        assert 10_000_000 <= magic < 10_065_536

        # 3. Test actual MT5 placement with this Wolf signal
        with patch("src.meta.trader._mt5_symbol_select", return_value=True), \
             patch("src.meta.trader._ensure_mt5_connection", return_value=True), \
             patch("src.meta.trader._mt5_symbol_info", return_value=_mock_symbol_info()), \
             patch("src.meta.trader._mt5_symbol_info_tick", return_value=_mock_tick(4207.5, 4208.0)), \
             patch("src.meta.trader.current_price_for_action", return_value=(4208.0, "tick.ask")), \
             patch("src.meta.trader.validate_entry_zone") as mock_entry_val, \
             patch("src.meta.trader.resolve_trade_lot", return_value=LotCalculationResult(lot_size=0.10, method="risk_based", risk_amount=100.0, actual_risk=100.0, can_place=True)), \
             patch("src.meta.trader._send_single_order") as mock_send, \
             patch("src.meta.trader._start_tp1_monitor_thread") as mock_monitor:

            er = MagicMock()
            er.is_valid = True
            er.order_type = MagicMock(value="MARKET")
            er.entry_price = 4208.0
            er.price_status = "IN_ZONE"
            mock_entry_val.return_value = er
            mock_send.return_value = (True, [8001], "lid2", 4208.0, True)

            result = place_trade(signal)
            assert result.ok is True

            # Exactly 3 orders placed according to 3 TPs
            assert mock_send.call_count == 3
            assert mock_send.call_args_list[0][0][3] == 4215.0  # Leg 1 TP
            assert mock_send.call_args_list[1][0][3] == 4220.0  # Leg 2 TP
            assert mock_send.call_args_list[2][0][3] == 4225.0  # Leg 3 TP

            # TP1 monitor started on TP1=4215.0
            mock_monitor.assert_called_once()
            assert mock_monitor.call_args[0][1] == 4215.0

    def test_breakeven_updates_all_open_legs_for_signal_magic(self):
        """
        Verify that move_sl_to_breakeven_for_signal updates ALL remaining
        open positions for that signal's magic to breakeven with point buffer.
        """
        magic = 10_000_123
        symbol = "XAUUSD"

        # 2 open BUY positions left after TP1 hit (open at 4208.0)
        pos1 = MagicMock(
            ticket=55501,
            magic=magic,
            symbol=symbol,
            type=0,  # BUY
            price_open=4208.0,
            sl=4198.0,
            tp=4220.0,
        )
        pos2 = MagicMock(
            ticket=55502,
            magic=magic,
            symbol=symbol,
            type=0,  # BUY
            price_open=4208.0,
            sl=4198.0,
            tp=4225.0,
        )

        with patch("src.meta.trader._ensure_mt5_connection", return_value=True), \
             patch("src.meta.trader._mt5_positions_get", return_value=[pos1, pos2]), \
             patch("src.meta.trader._mt5_symbol_info", return_value=_mock_symbol_info()), \
             patch("src.meta.trader._order_send_with_retry") as mock_order_send:

            ok_res = MagicMock(retcode=mt5.TRADE_RETCODE_DONE, comment="ok")
            mock_order_send.return_value = (ok_res, None, 1)

            move_sl_to_breakeven_for_signal(symbol, magic, [55501, 55502], notify=None)

            # Both legs must have SL moved to breakeven: open_price + point = 4208.0 + 0.01 = 4208.01
            assert mock_order_send.call_count == 2
            req1 = mock_order_send.call_args_list[0][0][0]
            req2 = mock_order_send.call_args_list[1][0][0]
            assert req1["action"] == mt5.TRADE_ACTION_SLTP
            assert req1["position"] == 55501
            assert req1["sl"] == 4208.01
            assert req2["position"] == 55502
            assert req2["sl"] == 4208.01

    def test_breakeven_for_sell_signal(self):
        """
        Verify breakeven for SELL position subtracts 1 point buffer (price_open - point).
        """
        magic = 9_000_456
        symbol = "XAUUSD"

        sell_pos = MagicMock(
            ticket=66601,
            magic=magic,
            symbol=symbol,
            type=1,  # SELL
            price_open=4215.0,
            sl=4222.0,
            tp=4190.0,
        )

        with patch("src.meta.trader._ensure_mt5_connection", return_value=True), \
             patch("src.meta.trader._mt5_positions_get", return_value=[sell_pos]), \
             patch("src.meta.trader._mt5_symbol_info", return_value=_mock_symbol_info()), \
             patch("src.meta.trader._order_send_with_retry") as mock_order_send:

            ok_res = MagicMock(retcode=mt5.TRADE_RETCODE_DONE, comment="ok")
            mock_order_send.return_value = (ok_res, None, 1)

            move_sl_to_breakeven_for_signal(symbol, magic, [66601], notify=None)

            assert mock_order_send.call_count == 1
            req = mock_order_send.call_args[0][0]
            assert req["action"] == mt5.TRADE_ACTION_SLTP
            # Breakeven for SELL: open_price - point = 4215.0 - 0.01 = 4214.99
            assert req["sl"] == 4214.99
