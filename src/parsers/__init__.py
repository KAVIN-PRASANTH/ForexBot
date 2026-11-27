"""
Parsers module for extracting trading signals from various channels
Each channel has its own parser to handle different signal formats
"""
from .channel_manager import (
    get_parser_for_channel,
    channel_uses_risk_based_lot,
    get_registered_channels,
)
from .tania_trading import parse_signal as parse_tania_trading
from .wolf_trading import parse_signal as parse_wolf_trading

__all__ = [
    "get_parser_for_channel",
    "channel_uses_risk_based_lot",
    "get_registered_channels",
    "parse_tania_trading",
    "parse_wolf_trading",
]
