"""MT5/history helper utilities shared by analytics backends."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import MetaTrader5 as mt5


IST = timezone(timedelta(hours=5, minutes=30))


def _utc_now_iso() -> str:
    """Return current timestamp formatted in IST."""
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


def _parse_iso_utc(ts: Any) -> Optional[datetime]:
    s = str(ts or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_ticket_cell(v: Any) -> int:
    """Normalize MT5 tickets that may be stored as strings/floats."""
    if v is None or v == "" or str(v).strip().lower() in ("none", "nan"):
        return 0
    s = str(v).strip()
    if s.isdigit():
        return int(s)
    try:
        f = float(s)
        if f != f:
            return 0
        return int(round(f))
    except (TypeError, ValueError):
        return 0


def _history_select_recent(days: int = 120) -> None:
    fn = getattr(mt5, "history_select", None)
    if not callable(fn):
        return
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    fn(start, end)


def _history_order_by_ticket(order_ticket: int):
    """Return one historical order row for a ticket, or None."""
    _history_select_recent()
    fn = getattr(mt5, "history_orders_get", None)
    if not callable(fn) or not order_ticket:
        return None
    try:
        rows = fn(ticket=int(order_ticket))
    except (TypeError, ValueError, OSError):
        return None
    if rows is None:
        return None
    if isinstance(rows, tuple):
        return rows[0] if rows else None
    if isinstance(rows, list) and rows:
        return rows[0]
    return rows


def _history_deals_for_order_ticket(order_ticket: int) -> List[Any]:
    _history_select_recent()
    fn = getattr(mt5, "history_deals_get", None)
    if not callable(fn) or not order_ticket:
        return []
    end = datetime.now(timezone.utc) + timedelta(days=1)
    start = end - timedelta(days=180)
    try:
        rows = fn(start, end) or []
    except (TypeError, ValueError, OSError):
        return []
    return [d for d in rows if int(getattr(d, "order", 0) or 0) == int(order_ticket)]


def _position_id_for_order_ticket(order_ticket: int) -> int:
    ho = _history_order_by_ticket(order_ticket)
    pid = int(getattr(ho, "position_id", 0) or 0) if ho is not None else 0
    if pid > 0:
        return pid
    for d in _history_deals_for_order_ticket(order_ticket):
        pid = int(getattr(d, "position_id", 0) or 0)
        if pid > 0:
            return pid
    return 0


def _position_by_ticket(ticket: int):
    pos = mt5.positions_get(ticket=ticket)
    if pos and len(pos) > 0:
        return pos[0]
    return None


def _deal_entry_kind(deal: Any) -> int:
    raw = getattr(deal, "entry", None)
    if raw is None:
        return -1
    try:
        return int(raw)
    except (TypeError, ValueError):
        return -1


def _closing_deals(deals: List[Any]) -> List[Any]:
    """Return realized/closing deals only."""
    entry_in = int(getattr(mt5, "DEAL_ENTRY_IN", 0))
    close_entries = {
        int(getattr(mt5, "DEAL_ENTRY_OUT", 1)),
        int(getattr(mt5, "DEAL_ENTRY_INOUT", 2)),
        int(getattr(mt5, "DEAL_ENTRY_OUT_BY", 3)),
    }
    out: List[Any] = []
    for d in deals or []:
        entry_type = _deal_entry_kind(d)
        if entry_type in close_entries:
            out.append(d)
            continue
        if entry_type == entry_in:
            continue
        profit = float(getattr(d, "profit", 0) or 0)
        commission = float(getattr(d, "commission", 0) or 0)
        swap = float(getattr(d, "swap", 0) or 0)
        if profit or commission or swap:
            out.append(d)
    return out


def _deals_for_position(position_id: int) -> Tuple[List[Any], List[Any], float, float, float]:
    _history_select_recent()
    end = datetime.now(timezone.utc) + timedelta(days=1)
    start = datetime.now(timezone.utc) - timedelta(days=180)
    raw_deals = list(mt5.history_deals_get(start, end, position=position_id) or [])
    pid = int(position_id or 0)
    deals = [d for d in raw_deals if int(getattr(d, "position_id", 0) or 0) == pid]
    close_deals = _closing_deals(deals)
    profit = sum(float(getattr(d, "profit", 0) or 0) for d in close_deals)
    commission = sum(float(getattr(d, "commission", 0) or 0) for d in deals)
    swap = sum(float(getattr(d, "swap", 0) or 0) for d in deals)
    return deals, close_deals, profit, commission, swap


def _entry_close_from_deals(deals) -> Tuple[float, float]:
    """Return opening and closing prices from MT5 deal history."""
    entry_in = int(getattr(mt5, "DEAL_ENTRY_IN", 0))
    close_entries = {
        int(getattr(mt5, "DEAL_ENTRY_OUT", 1)),
        int(getattr(mt5, "DEAL_ENTRY_INOUT", 2)),
        int(getattr(mt5, "DEAL_ENTRY_OUT_BY", 3)),
    }

    entry_price = 0.0
    close_price = 0.0
    for d in deals or []:
        entry_type = _deal_entry_kind(d)
        px = float(getattr(d, "price", 0) or 0)
        if entry_type == entry_in and px > 0 and entry_price == 0.0:
            entry_price = px
        if entry_type in close_entries and px > 0:
            close_price = px
    return entry_price, close_price


# Net reward (profit + commission + swap) within this band counts as breakeven
# after TP1 moved SL to BE — spread/fees often leave a small negative like -0.78.
_BREAKEVEN_REWARD_USD_TOLERANCE = 2.0


def _breakeven_price_tolerance(symbol: str) -> float:
    info = mt5.symbol_info(symbol) if symbol else None
    point = float(getattr(info, "point", 0) or 0) if info is not None else 0.0
    if point > 0:
        return point * 15
    return 0.0


def _win_loss_label(
    total: float,
    entry_price: float = 0.0,
    close_price: float = 0.0,
    *,
    symbol: str = "",
    close_reason: Optional[int] = None,
) -> str:
    tol = _BREAKEVEN_REWARD_USD_TOLERANCE
    if abs(total) <= tol:
        return "BREAKEVEN"
    deal_reason_sl = int(getattr(mt5, "DEAL_REASON_SL", 4))
    if (
        close_reason == deal_reason_sl
        and entry_price > 0
        and close_price > 0
        and abs(close_price - entry_price) <= _breakeven_price_tolerance(symbol)
    ):
        return "BREAKEVEN"
    if total > 0:
        return "WIN"
    return "LOSS"


def _terminal_updates_for_vanished_pending(
    symbol: str,
    trade_magic: int,
    order_ticket: int,
    entry_hint: float,
) -> Optional[Dict[str, Any]]:
    """
    A pending order vanished from live orders. Use MT5 history/positions to decide
    whether it became OPEN, CLOSED, REMOVED, EXPIRED, or REJECTED.
    """
    ho = _history_order_by_ticket(order_ticket)
    if ho is None:
        return None

    state = int(getattr(ho, "state", -1) or -1)
    s_filled = int(getattr(mt5, "ORDER_STATE_FILLED", 4))
    s_partial = int(getattr(mt5, "ORDER_STATE_PARTIAL", 3))
    s_canceled = int(getattr(mt5, "ORDER_STATE_CANCELED", 2))
    s_rejected = int(getattr(mt5, "ORDER_STATE_REJECTED", 5))
    s_expired = int(getattr(mt5, "ORDER_STATE_EXPIRED", 6))

    updates: Dict[str, Any] = {}

    if state == s_canceled:
        now_ts = _utc_now_iso()
        updates["status"] = "REMOVED"
        updates["reward_usd"] = 0.0
        updates["win_loss"] = "REMOVED"
        updates["closed_at_utc"] = now_ts
        updates["closed_at_ist"] = now_ts
        return updates

    if state == s_rejected:
        now_ts = _utc_now_iso()
        updates["status"] = "REJECTED"
        updates["reward_usd"] = 0.0
        updates["win_loss"] = "REJECTED"
        updates["closed_at_utc"] = now_ts
        updates["closed_at_ist"] = now_ts
        return updates

    if state == s_expired:
        now_ts = _utc_now_iso()
        updates["status"] = "EXPIRED"
        updates["reward_usd"] = 0.0
        updates["win_loss"] = "EXPIRED"
        updates["closed_at_utc"] = now_ts
        updates["closed_at_ist"] = now_ts
        return updates

    if state in (s_filled, s_partial):
        pid = _position_id_for_order_ticket(order_ticket)
        if pid > 0:
            p = _position_by_ticket(pid)
            if p is not None:
                updates["position_ticket"] = str(pid)
                updates["status"] = "OPEN"
                return updates
            deals, close_deals, net_p, comm, sw = _deals_for_position(pid)
            if close_deals:
                last = max(close_deals, key=lambda d: int(getattr(d, "time", 0) or 0))
                tclose = int(getattr(last, "time", 0) or 0)
                ts_close = (
                    datetime.fromtimestamp(tclose, tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")
                    if tclose
                    else _utc_now_iso()
                )
                updates["closed_at_utc"] = ts_close
                updates["closed_at_ist"] = ts_close
                reward = round(net_p + comm + sw, 2)
                updates["reward_usd"] = reward
                ep, cp = _entry_close_from_deals(deals)
                updates["win_loss"] = _win_loss_label(
                    reward,
                    ep,
                    cp,
                    symbol=symbol,
                    close_reason=int(getattr(last, "reason", -1) or -1),
                )
                updates["status"] = "CLOSED"
                updates["position_ticket"] = str(pid)
                return updates

        positions = mt5.positions_get(symbol=symbol) or []
        cands = [p for p in positions if int(p.magic) == int(trade_magic)]
        best = None
        best_d = None
        for p in cands:
            d = abs(float(p.price_open) - float(entry_hint)) if entry_hint else 0.0
            if best is None or d < best_d:
                best = p
                best_d = d
        if best is not None:
            updates["position_ticket"] = str(int(best.ticket))
            updates["status"] = "OPEN"
            return updates

    return None
