"""
Tests for Tania Trading Academy signal parser and channel manager wiring.
"""
from __future__ import annotations

import pytest

from src.config.settings import TANIA_TRADING_ACADEMY_PEER_ID
from src.meta.trader import _resolve_multi_legs, _resolve_tp1_monitor_level
from src.parsers.channel_manager import (
    channel_uses_risk_based_lot,
    get_parser_for_channel,
)
from src.parsers.plausibility import is_plausible_trade_post
from src.parsers.tania_trading import is_tania_status_or_recap, parse_signal
from src.risk_management.validator import validate_signal


class TestTaniaTradingParser:
    def test_parse_buy_signal(self):
        message = """
🔔 New Signal: Gold/XAUUSD

🔷 Buy: 4185 - 4187
🔴 SL: 4179
✔️ TP1: 4193
✔️ TP2: 4206
        """
        assert is_plausible_trade_post(message)
        result = parse_signal(message)

        assert result is not None
        assert result["symbol"] == "XAUUSD"
        assert result["action"] == "BUY"
        assert result["entry_min"] == 4185.0
        assert result["entry_max"] == 4187.0
        assert result["entry"] == 4187.0
        assert result["sl"] == 4179.0
        assert result["tp"] == [4193.0, 4206.0]
        assert len(result["tp"]) == 2
        assert result["source"] == "TANIATRADING"

        # Validate standard pipeline
        val = validate_signal(result)
        assert val.is_valid, f"Validation errors: {val.errors}"

        # Resolve legs: must be 2 legs matching 2 TPs
        legs = _resolve_multi_legs(result)
        assert legs is not None
        assert len(legs) == 2
        assert legs[0] == (4185.0, 4193.0)
        assert legs[1] == (4185.0, 4206.0)

        # TP1 monitor level must be the first TP
        tp1 = _resolve_tp1_monitor_level(result, multi_legs=legs, tps=result["tp"])
        assert tp1 == 4193.0

    def test_parse_sell_signal(self):
        message = """
🔔 New Signal: Gold/XAUUSD

🔴 Sell: 4212.5 - 4215.5
🔴 SL: 4222
✔️ TP1: 4205
✔️ TP2: 4190
        """
        assert is_plausible_trade_post(message)
        result = parse_signal(message)

        assert result is not None
        assert result["symbol"] == "XAUUSD"
        assert result["action"] == "SELL"
        assert result["entry_min"] == 4212.5
        assert result["entry_max"] == 4215.5
        assert result["entry"] == 4212.5
        assert result["sl"] == 4222.0
        assert result["tp"] == [4205.0, 4190.0]
        assert len(result["tp"]) == 2
        assert result["source"] == "TANIATRADING"

        val = validate_signal(result)
        assert val.is_valid, f"Validation errors: {val.errors}"

        legs = _resolve_multi_legs(result)
        assert legs is not None
        assert len(legs) == 2
        assert legs[0] == (4212.5, 4205.0)
        assert legs[1] == (4212.5, 4190.0)

        tp1 = _resolve_tp1_monitor_level(result, multi_legs=legs, tps=result["tp"])
        assert tp1 == 4205.0

    def test_recap_and_status_filtered(self):
        recap = "🏆 Scorecard for today: +120 pips profit running!"
        assert is_tania_status_or_recap(recap)
        assert parse_signal(recap) is None

        partial_close = "Close 50% of the trade and take some profits now!"
        assert is_tania_status_or_recap(partial_close)
        assert parse_signal(partial_close) is None

    def test_channel_manager_registration(self):
        parser_by_id = get_parser_for_channel(TANIA_TRADING_ACADEMY_PEER_ID)
        assert parser_by_id == parse_signal

        parser_by_title = get_parser_for_channel("Tania Trading Academy ☀️")
        assert parser_by_title == parse_signal

        parser_by_username = get_parser_for_channel("TaniaTradingAcademyOfficial")
        assert parser_by_username == parse_signal

        assert channel_uses_risk_based_lot(TANIA_TRADING_ACADEMY_PEER_ID) is True
        assert channel_uses_risk_based_lot("Tania Trading Academy ☀️") is True
