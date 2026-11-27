"""Utilities for turning MT5 tick/info objects into usable trade prices."""
from __future__ import annotations

from typing import Any, Optional


def _positive_float(value: Any) -> Optional[float]:
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    if price > 0:
        return price
    return None


def current_price_for_action(action: str, tick: Any = None, symbol_info: Any = None) -> tuple[Optional[float], str]:
    """
    Return a positive market price for the trade side.

    MT5 can occasionally return a tick where the requested side is ``0.0`` even
    though another field contains the live price. Prefer the executable side
    first, then fall back to last/opposite quotes instead of treating zero as a
    real market price.
    """
    normalized_action = str(action or "").strip().upper()
    preferred_side = "ask" if normalized_action == "BUY" else "bid"
    opposite_side = "bid" if preferred_side == "ask" else "ask"

    candidates = (
        (tick, preferred_side, f"tick.{preferred_side}"),
        (symbol_info, preferred_side, f"symbol_info.{preferred_side}"),
        (tick, "last", "tick.last"),
        (symbol_info, "last", "symbol_info.last"),
        (tick, opposite_side, f"tick.{opposite_side}"),
        (symbol_info, opposite_side, f"symbol_info.{opposite_side}"),
    )

    for source, attr, label in candidates:
        if source is None:
            continue
        price = _positive_float(getattr(source, attr, None))
        if price is not None:
            return price, label

    return None, "unavailable"
