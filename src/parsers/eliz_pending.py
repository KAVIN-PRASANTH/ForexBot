"""In-memory store linking Eliz alert-line trades to later full-format updates."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from .eliz_fx_academy import alert_entry_matches_full, full_entry_range


def _eliz_symbol_key(symbol: str) -> str:
    """Canonical logical symbol (e.g. XAUUSD) for Eliz pending dedup."""
    from src.parsers.symbol_aliases import _SYMBOL_ALIASES

    raw = str(symbol or "").strip().upper()
    if not raw:
        return ""
    if raw in _SYMBOL_ALIASES:
        return _SYMBOL_ALIASES[raw]
    stem = raw.split(".", 1)[0].rstrip("#")
    if stem in _SYMBOL_ALIASES:
        return _SYMBOL_ALIASES[stem]
    return raw


def _eliz_symbols_match(left: str, right: str) -> bool:
    """True when two parser/broker symbols refer to the same instrument."""
    a = _eliz_symbol_key(left)
    b = _eliz_symbol_key(right)
    return bool(a and b and a == b)


def entry_value_in_signal_range(price: float, signal: Dict[str, Any]) -> bool:
    """True when ``price`` lies inside the alert/full entry quotes (inclusive)."""
    try:
        px = round(float(price), 5)
    except (TypeError, ValueError):
        return False
    low, high = full_entry_range(signal)
    if low is None or high is None:
        try:
            return abs(px - round(float(signal.get("entry")), 5)) < 1e-4
        except (TypeError, ValueError):
            return False
    return low - 1e-4 <= px <= high + 1e-4

_PENDING_TTL_SEC = 2 * 60 * 60


@dataclass
class ElizUpdateTarget:
    trade_magic: int
    reason: str
    pending: Optional["ElizPendingAlert"] = None


@dataclass
class ElizPendingAlert:
    chat_id: int
    symbol: str
    action: str
    entry: float
    trade_magic: int
    created_at: float

    @property
    def key(self) -> Tuple[int, str, str, float]:
        return (self.chat_id, self.symbol, self.action, round(float(self.entry), 5))


_pending: Dict[Tuple[int, str, str, float], ElizPendingAlert] = {}


def _prune() -> None:
    now = time.monotonic()
    stale = [k for k, p in _pending.items() if now - p.created_at > _PENDING_TTL_SEC]
    for key in stale:
        _pending.pop(key, None)


def register_pending(
    *,
    chat_id: int,
    symbol: str,
    action: str,
    entry: float,
    trade_magic: int,
) -> ElizPendingAlert:
    _prune()
    key = (
        int(chat_id),
        str(symbol),
        str(action).upper(),
        round(float(entry), 5),
    )
    existing = _pending.get(key)
    if existing is not None:
        return existing
    row = ElizPendingAlert(
        chat_id=int(chat_id),
        symbol=str(symbol),
        action=str(action).upper(),
        entry=round(float(entry), 5),
        trade_magic=int(trade_magic),
        created_at=time.monotonic(),
    )
    _pending[row.key] = row
    return row


def find_overlapping_pending_alert(
    chat_id: int,
    alert: Dict[str, Any],
) -> Optional[ElizPendingAlert]:
    """
    Return an unresolved alert already registered for the same trade intent.

    Covers sequences like ``Buying area 4464-4465`` then ``GOLD Buy 4465`` —
    the second line is a confirmation, not a new entry.
    """
    _prune()
    symbol = str(alert.get("symbol") or "")
    action = str(alert.get("action") or "").upper()
    if not symbol or not action:
        return None

    try:
        new_entry = round(float(alert.get("entry")), 5)
    except (TypeError, ValueError):
        return None

    matches: list[ElizPendingAlert] = []
    for pending in _pending.values():
        if pending.chat_id != int(chat_id):
            continue
        if pending.action != action or not _eliz_symbols_match(pending.symbol, symbol):
            continue
        pending_as_signal = {
            "entry": pending.entry,
            "entry_quote_first": pending.entry,
            "entry_quote_second": pending.entry,
        }
        if entry_value_in_signal_range(pending.entry, alert):
            matches.append(pending)
            continue
        if entry_value_in_signal_range(new_entry, pending_as_signal):
            matches.append(pending)
            continue
        if alert_entry_matches_full(pending.entry, alert):
            matches.append(pending)

    if not matches:
        return None
    return max(matches, key=lambda p: p.created_at)


def find_matching_pending(chat_id: int, full_signal: Dict[str, Any]) -> Optional[ElizPendingAlert]:
    """Return the newest unresolved alert on this chat that matches the full-format range."""
    _prune()
    symbol = str(full_signal.get("symbol") or "")
    action = str(full_signal.get("action") or "").upper()
    matches = [
        p
        for p in _pending.values()
        if p.chat_id == int(chat_id)
        and p.symbol == symbol
        and p.action == action
        and alert_entry_matches_full(p.entry, full_signal)
    ]
    if not matches:
        return None
    return max(matches, key=lambda p: p.created_at)


def find_eliz_full_update_target(
    chat_id: int,
    full_signal: Dict[str, Any],
) -> Optional[ElizUpdateTarget]:
    """
    Resolve an existing Eliz trade to update from a full-format message.

    1. Pending alert whose entry falls in the full range.
    2. Open Eliz position/pending on MT5 whose entry price falls in the range.
    """
    pending = find_matching_pending(chat_id, full_signal)
    if pending:
        from src.meta.trader import eliz_pending_still_live

        sym = str(full_signal.get("symbol") or pending.symbol)
        live, checked = eliz_pending_still_live(sym, pending.trade_magic)
        if checked and not live:
            pop_pending_by_magic_any_chat(pending.trade_magic)
        else:
            return ElizUpdateTarget(
                trade_magic=pending.trade_magic,
                reason=f"alert entry {pending.entry}",
                pending=pending,
            )

    low, high = full_entry_range(full_signal)
    if low is None or high is None:
        return None

    from src.meta.trader import find_eliz_trade_magic_in_entry_range

    magic = find_eliz_trade_magic_in_entry_range(
        str(full_signal.get("symbol") or ""),
        str(full_signal.get("action") or ""),
        low,
        high,
    )
    if magic is None:
        return None
    return ElizUpdateTarget(
        trade_magic=int(magic),
        reason=f"open Eliz trade in range {low}-{high}",
    )


def pop_pending(pending: ElizPendingAlert) -> None:
    _pending.pop(pending.key, None)


def pop_pending_by_magic(chat_id: int, trade_magic: int) -> None:
    """Drop in-memory alert rows after their MT5 pending order was cancelled."""
    _prune()
    magic = int(trade_magic)
    keys = [
        k
        for k, p in _pending.items()
        if p.chat_id == int(chat_id) and p.trade_magic == magic
    ]
    for key in keys:
        _pending.pop(key, None)


def pop_pending_by_magic_any_chat(trade_magic: int) -> None:
    """Drop all in-memory alert rows for ``trade_magic`` (any chat)."""
    _prune()
    magic = int(trade_magic)
    keys = [k for k, p in _pending.items() if p.trade_magic == magic]
    for key in keys:
        _pending.pop(key, None)


def clear_chat(chat_id: int) -> None:
    keys = [k for k in _pending if k[0] == int(chat_id)]
    for key in keys:
        _pending.pop(key, None)
