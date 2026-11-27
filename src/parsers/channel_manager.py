"""
Channel manager for handling signal parsing across different trading channels.
Maps channels to their respective parsers.
"""
import unicodedata

from src.config.settings import (
    ELIZFXACADEMY_TELEGRAM_PEER_ID,
    MYBILLIONFOREX_TELEGRAM_PEER_ID,
    MYBILLION_PREMIUM_PEER_ID,
    TOPTRADINGSIGNALS_CHANNEL_PEER_ID,
    TANIA_TRADING_ACADEMY_PEER_ID,
    WOLF_TRADING_VIP_PEER_ID,
)

from .eliz_fx_academy import parse_signal as parse_eliz_fx_academy
from .my_billion_forex import parse_signal as parse_my_billion_forex
from .top_trading_signals import parse_signal as parse_top_trading_signals
from .tania_trading import parse_signal as parse_tania_trading
from .wolf_trading import parse_signal as parse_wolf_trading

# Channel -> parser mapping. Keys may be numeric peer id, @username, or chat title.
CHANNEL_PARSER_MAP = {
    "collectivesignals9626": {
        "parser": parse_top_trading_signals,
        "risk_based": True,
    },
    ELIZFXACADEMY_TELEGRAM_PEER_ID: {
        "parser": parse_eliz_fx_academy,
        "risk_based": True,
    },
    "Eliz FX Academy": {
        "parser": parse_eliz_fx_academy,
        "risk_based": True,
    },
    MYBILLIONFOREX_TELEGRAM_PEER_ID: {
        "parser": parse_my_billion_forex,
        "risk_based": True,
    },
    MYBILLION_PREMIUM_PEER_ID: {
        "parser": parse_my_billion_forex,
        "risk_based": True,
    },
    "MY BILLION FX PREMIUM": {
        "parser": parse_my_billion_forex,
        "risk_based": True,
    },
    "MY BILLION FX PREMIUM™": {
        "parser": parse_my_billion_forex,
        "risk_based": True,
    },
    "My Billion Premium": {
        "parser": parse_my_billion_forex,
        "risk_based": True,
    },
    "mybillion premium": {
        "parser": parse_my_billion_forex,
        "risk_based": True,
    },
    "mybillion preminu": {
        "parser": parse_my_billion_forex,
        "risk_based": True,
    },
    "Forex_Trades_MyBillion": {
        "parser": parse_my_billion_forex,
        "risk_based": True,
    },
    "My Billion Forex Trade": {
        "parser": parse_my_billion_forex,
        "risk_based": True,
    },
    "toptradingsignals": {
        "parser": parse_top_trading_signals,
        "risk_based": True,
    },
    "top_tradingsignals": {
        "parser": parse_top_trading_signals,
        "risk_based": True,
    },
    "Best Forex & Gold Signals": {
        "parser": parse_top_trading_signals,
        "risk_based": True,
    },
    TOPTRADINGSIGNALS_CHANNEL_PEER_ID: {
        "parser": parse_top_trading_signals,
        "risk_based": True,
    },
    TANIA_TRADING_ACADEMY_PEER_ID: {
        "parser": parse_tania_trading,
        "risk_based": True,
    },
    "TaniaTradingAcademyOfficial": {
        "parser": parse_tania_trading,
        "risk_based": True,
    },
    "Tania Trading Academy Official": {
        "parser": parse_tania_trading,
        "risk_based": True,
    },
    "Tania Trading Academy ☀️": {
        "parser": parse_tania_trading,
        "risk_based": True,
    },
    "Tania Trading Academy": {
        "parser": parse_tania_trading,
        "risk_based": True,
    },
    "taniatradingacademy": {
        "parser": parse_tania_trading,
        "risk_based": True,
    },
    WOLF_TRADING_VIP_PEER_ID: {
        "parser": parse_wolf_trading,
        "risk_based": True,
    },
    "WOLF TRADING PREMIUM (VIP)™": {
        "parser": parse_wolf_trading,
        "risk_based": True,
    },
    "WOLF TRADING PREMIUM (VIP)": {
        "parser": parse_wolf_trading,
        "risk_based": True,
    },
    "WOLF TRADING PREMIUM": {
        "parser": parse_wolf_trading,
        "risk_based": True,
    },
    "WOLF TRADING": {
        "parser": parse_wolf_trading,
        "risk_based": True,
    },
    "wolftrading": {
        "parser": parse_wolf_trading,
        "risk_based": True,
    },
}


def normalize_channel_name(channel_name):
    """Lowercase + alphanumeric-only normalization for fuzzy channel matching."""
    if not channel_name:
        return None
    s = unicodedata.normalize("NFKC", str(channel_name))
    return "".join(ch.lower() for ch in s if ch.isalnum())


def get_parser_for_channel(channel_name):
    """Return the parser callable for ``channel_name`` or None when unknown."""
    config = CHANNEL_PARSER_MAP.get(channel_name)
    if config:
        return config["parser"]

    normalized = normalize_channel_name(channel_name)
    if not normalized:
        return None

    scn = str(channel_name).strip()
    config = CHANNEL_PARSER_MAP.get(scn.lower()) or CHANNEL_PARSER_MAP.get(scn)
    if config:
        return config["parser"]

    for key, config in CHANNEL_PARSER_MAP.items():
        nk = normalize_channel_name(key)
        if nk and (nk == normalized or nk in normalized or normalized in nk):
            return config["parser"]
    return None


def channel_uses_risk_based_lot(channel_name):
    """True when the channel's parser opts into risk-based lot sizing."""
    config = CHANNEL_PARSER_MAP.get(channel_name)
    if config:
        return bool(config.get("risk_based"))

    normalized = normalize_channel_name(channel_name)
    if not normalized:
        return False

    scn = str(channel_name).strip()
    config = CHANNEL_PARSER_MAP.get(scn.lower()) or CHANNEL_PARSER_MAP.get(scn)
    if config:
        return bool(config.get("risk_based"))

    for key, config in CHANNEL_PARSER_MAP.items():
        nk = normalize_channel_name(key)
        if nk and (nk == normalized or nk in normalized or normalized in nk):
            return bool(config.get("risk_based"))
    return False


def get_registered_channels():
    """List of all channel keys currently wired to a parser."""
    return list(CHANNEL_PARSER_MAP.keys())
