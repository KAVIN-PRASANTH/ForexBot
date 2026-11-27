"""Meta (MetaTrader5) module for trade execution and management."""
from .trader import (
    apply_eliz_sl_tp,
    cancel_eliz_unfilled_pendings_for_new_alert,
    cancel_unfilled_pendings_for_new_signal,
    find_eliz_trade_magic_in_entry_range,
    init_mt5,
    monitor_tp1,
    move_sl_to_breakeven_for_signal,
    place_trade,
)

__all__ = [
    "apply_eliz_sl_tp",
    "cancel_eliz_unfilled_pendings_for_new_alert",
    "cancel_unfilled_pendings_for_new_signal",
    "find_eliz_trade_magic_in_entry_range",
    "init_mt5",
    "monitor_tp1",
    "move_sl_to_breakeven_for_signal",
    "place_trade",
]
