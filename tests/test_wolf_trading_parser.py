"""
Tests for WOLF TRADING PREMIUM (VIP)™ signal parser and channel manager wiring.
"""
from __future__ import annotations

import pytest

from src.config.settings import WOLF_TRADING_VIP_PEER_ID
from src.meta.trader import _resolve_multi_legs, _resolve_tp1_monitor_level
from src.parsers.channel_manager import (
    channel_uses_risk_based_lot,
    get_parser_for_channel,
)
from src.parsers.plausibility import is_plausible_trade_post
from src.parsers.wolf_trading import is_wolf_status_or_recap, parse_signal
from src.risk_management.validator import validate_signal


class TestWolfTradingParser:
    def test_parse_buy_signal(self):
        message = """
📊BUY#XAUUSD (GOLD) ARIUND@ 4210-4205

✅ TP¹  : 4215
✅ TP² :  4220
✅ TP³ :  4225++

❌ SL  :4198
        """
        assert is_plausible_trade_post(message)
        result = parse_signal(message)

        assert result is not None
        assert result["symbol"] == "XAUUSD"
        assert result["action"] == "BUY"
        assert result["entry_min"] == 4205.0
        assert result["entry_max"] == 4210.0
        assert result["entry"] == 4210.0
        assert result["sl"] == 4198.0
        assert result["tp"] == [4215.0, 4220.0, 4225.0]
        assert len(result["tp"]) == 3
        assert result["source"] == "WOLFTRADING"

        # Validate standard pipeline
        val = validate_signal(result)
        assert val.is_valid, f"Validation errors: {val.errors}"

        # Resolve legs: must be 3 legs matching 3 TPs
        legs = _resolve_multi_legs(result)
        assert legs is not None
        assert len(legs) == 3
        assert legs[0] == (4210.0, 4215.0)
        assert legs[1] == (4210.0, 4220.0)
        assert legs[2] == (4210.0, 4225.0)

        # TP1 monitor level must be the first TP
        tp1 = _resolve_tp1_monitor_level(result, multi_legs=legs, tps=result["tp"])
        assert tp1 == 4215.0

    def test_parse_sell_signal(self):
        message = """
📊SELL#XAUUSD (GOLD) BELOW@ 4187-4193

✅ TP¹  : 4180
✅ TP² :  4170
✅ TP³ :  4160++

❌ SL  :4202
        """
        assert is_plausible_trade_post(message)
        result = parse_signal(message)

        assert result is not None
        assert result["symbol"] == "XAUUSD"
        assert result["action"] == "SELL"
        assert result["entry_min"] == 4187.0
        assert result["entry_max"] == 4193.0
        assert result["entry"] == 4187.0
        assert result["sl"] == 4202.0
        assert result["tp"] == [4180.0, 4170.0, 4160.0]
        assert len(result["tp"]) == 3
        assert result["source"] == "WOLFTRADING"

        val = validate_signal(result)
        assert val.is_valid, f"Validation errors: {val.errors}"

        legs = _resolve_multi_legs(result)
        assert legs is not None
        assert len(legs) == 3
        assert legs[0] == (4187.0, 4180.0)
        assert legs[1] == (4187.0, 4170.0)
        assert legs[2] == (4187.0, 4160.0)

        tp1 = _resolve_tp1_monitor_level(result, multi_legs=legs, tps=result["tp"])
        assert tp1 == 4180.0

    def test_quick_alert_without_levels_skipped(self):
        alert_only = "Gold buy now@4210"
        assert is_wolf_status_or_recap(alert_only)
        assert parse_signal(alert_only) is None

    def test_channel_manager_registration(self):
        parser_by_id = get_parser_for_channel(WOLF_TRADING_VIP_PEER_ID)
        assert parser_by_id == parse_signal

        parser_by_title = get_parser_for_channel("WOLF TRADING PREMIUM (VIP)™")
        assert parser_by_title == parse_signal

        parser_by_fuzzy = get_parser_for_channel("WOLF TRADING")
        assert parser_by_fuzzy == parse_signal

        assert channel_uses_risk_based_lot(WOLF_TRADING_VIP_PEER_ID) is True
        assert channel_uses_risk_based_lot("WOLF TRADING PREMIUM (VIP)™") is True
