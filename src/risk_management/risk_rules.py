"""
Risk management rules and parameters
Defines risk parameters and constraints for trading.
"""
import unicodedata
from dataclasses import dataclass
from typing import Dict, Optional

from src.config.settings import (
    ELIZFXACADEMY_TELEGRAM_PEER_ID,
    MYBILLION_PREMIUM_PEER_ID,
    TANIA_TRADING_ACADEMY_PEER_ID,
    TOPTRADINGSIGNALS_CHANNEL_PEER_ID,
    WOLF_TRADING_VIP_PEER_ID,
)

@dataclass
class RiskParameters:
    """
    Risk management parameters for trading.
    Define constraints and limits for position sizing and risk.
    """
    # Lot sizing uses fixed account-currency risk (see FIXED_RISK_USD in settings / .env)
    fixed_risk_usd: float = 70.0  # informational default; client reads FIXED_RISK_USD from config

    # Lot sizing
    min_lot_size: float = 0.01
    max_lot_size: float = 100.0
    default_lot_size: float = 0.10

    # Entry price constraints
    min_entry_distance_pips: float = 1.0
    max_entry_distance_pips: float = 500.0

    # Stop loss constraints
    min_sl_distance_pips: float = 1.0
    max_sl_distance_pips: float = 1000.0

    # Take profit constraints
    min_tp_distance_pips: float = 1.0
    risk_reward_ratio_min: float = 1.0

    # Daily limits
    max_trades_per_day: int = 10
    max_daily_loss_percent: float = 5.0

    def to_dict(self) -> Dict:
        return {
            "fixed_risk_usd": self.fixed_risk_usd,
            "min_lot_size": self.min_lot_size,
            "max_lot_size": self.max_lot_size,
            "default_lot_size": self.default_lot_size,
            "min_entry_distance_pips": self.min_entry_distance_pips,
            "max_entry_distance_pips": self.max_entry_distance_pips,
            "min_sl_distance_pips": self.min_sl_distance_pips,
            "max_sl_distance_pips": self.max_sl_distance_pips,
            "min_tp_distance_pips": self.min_tp_distance_pips,
            "risk_reward_ratio_min": self.risk_reward_ratio_min,
            "max_trades_per_day": self.max_trades_per_day,
            "max_daily_loss_percent": self.max_daily_loss_percent,
        }


_fixed_001_risk = RiskParameters(fixed_risk_usd=10.0, default_lot_size=0.01)
_fixed_010_usd_risk = RiskParameters(
    fixed_risk_usd=10.0,
    default_lot_size=0.01,
)
_fixed_70_usd_risk = RiskParameters(
    fixed_risk_usd=70.0,
    default_lot_size=0.10,
)
_fixed_100_usd_risk = _fixed_70_usd_risk  # alias for backwards compatibility
CHANNEL_RISK_PARAMS: Dict[str, RiskParameters] = {
    "collectivesignals9626": _fixed_010_usd_risk,
    -1001175415497: _fixed_100_usd_risk,
    MYBILLION_PREMIUM_PEER_ID: _fixed_100_usd_risk,
    "MY BILLION FX PREMIUM": _fixed_100_usd_risk,
    "MY BILLION FX PREMIUM™": _fixed_100_usd_risk,
    "My Billion Premium": _fixed_100_usd_risk,
    "mybillion premium": _fixed_100_usd_risk,
    "mybillion preminu": _fixed_100_usd_risk,
    "My Billion Forex Trade": _fixed_100_usd_risk,
    "Forex_Trades_MyBillion": _fixed_100_usd_risk,
    ELIZFXACADEMY_TELEGRAM_PEER_ID: _fixed_100_usd_risk,
    "Eliz FX Academy": _fixed_100_usd_risk,
    TANIA_TRADING_ACADEMY_PEER_ID: _fixed_100_usd_risk,
    "TaniaTradingAcademyOfficial": _fixed_100_usd_risk,
    "Tania Trading Academy Official": _fixed_100_usd_risk,
    "Tania Trading Academy ☀️": _fixed_100_usd_risk,
    "Tania Trading Academy": _fixed_100_usd_risk,
    "taniatradingacademy": _fixed_100_usd_risk,
    WOLF_TRADING_VIP_PEER_ID: _fixed_100_usd_risk,
    "WOLF TRADING PREMIUM (VIP)™": _fixed_100_usd_risk,
    "WOLF TRADING PREMIUM (VIP)": _fixed_100_usd_risk,
    "WOLF TRADING PREMIUM": _fixed_100_usd_risk,
    "WOLF TRADING": _fixed_100_usd_risk,
    "wolftrading": _fixed_100_usd_risk,
    "toptradingsignals": _fixed_010_usd_risk,
    "top_tradingsignals": _fixed_010_usd_risk,
    "Best Forex & Gold Signals": _fixed_010_usd_risk,
    TOPTRADINGSIGNALS_CHANNEL_PEER_ID: _fixed_010_usd_risk,
}


def _risk_channel_key(name: str) -> str:
    s = unicodedata.normalize("NFKC", str(name))
    return "".join(ch.lower() for ch in s if ch.isalnum())


def get_risk_parameters(channel_name: Optional[str] = None) -> RiskParameters:
    """Risk parameters for a specific channel; returns defaults when not configured."""
    if not channel_name:
        return RiskParameters()
    raw = str(channel_name).strip().lower()
    if raw in CHANNEL_RISK_PARAMS:
        return CHANNEL_RISK_PARAMS[raw]
    n = _risk_channel_key(channel_name)
    for key, params in CHANNEL_RISK_PARAMS.items():
        if _risk_channel_key(key) == n:
            return params
    return RiskParameters()
