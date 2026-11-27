"""
Database-backed trade analytics store.

This module preserves the public analytics API while persisting rows in MySQL.
"""
from __future__ import annotations

import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import MetaTrader5 as mt5

from src.config.settings import TRADE_ANALYTICS_ENABLED

_BACKEND_ROOT = Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.repositories import get_default_repository  # noqa: E402

from .mt5_reconcile_helpers import (  # noqa: E402
    IST,
    _closing_deals,
    _deals_for_position,
    _entry_close_from_deals,
    _history_select_recent,
    _parse_ticket_cell,
    _position_by_ticket,
    _position_id_for_order_ticket,
    _terminal_updates_for_vanished_pending,
    _utc_now_iso,
    _win_loss_label,
)

_TERMINAL_STATUSES = {"FAILED_SEND", "CLOSED", "REMOVED", "EXPIRED", "REJECTED"}


def _round_volume(value: Any) -> Optional[float]:
    try:
        vol = float(value or 0)
    except (TypeError, ValueError):
        return None
    if vol <= 0:
        return None
    return round(vol, 4)


def _entry_volume_from_deals(deals: List[Any]) -> Optional[float]:
    entry_in = int(getattr(mt5, "DEAL_ENTRY_IN", 0))
    total = 0.0
    for deal in deals or []:
        try:
            entry_kind = int(getattr(deal, "entry", -1))
        except (TypeError, ValueError):
            entry_kind = -1
        if entry_kind != entry_in:
            continue
        total += float(getattr(deal, "volume", 0) or 0)
    return _round_volume(total)


def _pending_order_updates(order: Any) -> Dict[str, Any]:
    updates: Dict[str, Any] = {"status": "PENDING", "reward_usd": 0.0}
    ticket = int(getattr(order, "ticket", 0) or 0)
    if ticket:
        updates["order_ticket"] = str(ticket)
    volume = _round_volume(
        getattr(order, "volume_initial", None)
        or getattr(order, "volume_current", None)
        or getattr(order, "volume", None)
    )
    if volume is not None:
        updates["lot_size"] = volume
    price_open = float(getattr(order, "price_open", 0) or 0)
    if price_open > 0:
        updates["entry_target_price"] = price_open
    return updates


def _live_position_updates(position: Any) -> Dict[str, Any]:
    updates: Dict[str, Any] = {"status": "OPEN"}
    ticket = int(getattr(position, "ticket", 0) or 0)
    if ticket:
        updates["position_ticket"] = str(ticket)
    volume = _round_volume(getattr(position, "volume", None))
    if volume is not None:
        updates["lot_size"] = volume
    reward = round(
        float(getattr(position, "profit", 0) or 0)
        + float(getattr(position, "swap", 0) or 0),
        2,
    )
    updates["reward_usd"] = reward
    return updates


@contextmanager
def _repo() -> Iterator[Any]:
    """Open a short-lived repository instance (Cloudflare D1 or MySQL)."""
    repo = get_default_repository()
    try:
        yield repo
    finally:
        session = getattr(repo, "session", None)
        if session is not None and hasattr(session, "close"):
            session.close()


def new_log_id() -> str:
    """Stable public helper used by the MT5 trader code."""
    return str(uuid.uuid4())


def append_trade_row(row: Dict[str, Any]) -> None:
    if not TRADE_ANALYTICS_ENABLED:
        return
    with _repo() as repo:
        repo.upsert_trade_row(row)


def update_trade_row(log_id: str, updates: Dict[str, Any]) -> None:
    if not TRADE_ANALYTICS_ENABLED:
        return
    with _repo() as repo:
        repo.update_trade_row(log_id, updates)


def find_log_ids_by_magic(symbol: str, trade_magic: int) -> List[str]:
    if not TRADE_ANALYTICS_ENABLED:
        return []
    with _repo() as repo:
        return repo.find_log_ids_by_magic(symbol, trade_magic)


def list_active_trade_rows() -> List[Dict[str, Any]]:
    if not TRADE_ANALYTICS_ENABLED:
        return []
    with _repo() as repo:
        return repo.list_active_trade_rows()


def list_recent_trade_rows(max_age_days: float = 7.0) -> List[Dict[str, Any]]:
    if not TRADE_ANALYTICS_ENABLED:
        return []
    with _repo() as repo:
        return repo.list_recent_trade_rows(max_age_days=max_age_days)


def refresh_row_from_mt5(
    log_id: str,
    symbol: str,
    trade_magic: int,
    entry_target_hint: Optional[float] = None,
    recheck_terminal: bool = False,
) -> bool:
    """
    Pull live state from MT5 into the DB row.

    Returns True when the row is terminal (CLOSED / FAILED_SEND / cancelled-like
    outcomes), which matches the Excel logger contract used by the watchdog.
    """
    if not TRADE_ANALYTICS_ENABLED or not log_id:
        return True

    with _repo() as repo:
        trade = repo.get_by_log_id(log_id)
        if trade is None:
            return True
        row = trade.as_row_dict()

        status = str(row.get("status") or "")
        if status in _TERMINAL_STATUSES and not recheck_terminal:
            return True

        send_ok = str(row.get("send_ok") or "").lower() in ("true", "1", "yes")
        if not send_ok:
            return True

        pos_ticket = _parse_ticket_cell(row.get("position_ticket"))
        order_ticket = _parse_ticket_cell(row.get("order_ticket"))

        updates: Dict[str, Any] = {}
        if order_ticket:
            resolved_pid = _position_id_for_order_ticket(order_ticket)
            if resolved_pid > 0 and resolved_pid != pos_ticket:
                pos_ticket = resolved_pid
                updates["position_ticket"] = str(resolved_pid)
        if updates:
            repo.update_trade_row(log_id, updates)
            row.update(updates)

        if pos_ticket:
            p = _position_by_ticket(pos_ticket)
            if p is not None:
                repo.update_trade_row(log_id, _live_position_updates(p))
                return False

            deals, close_deals, net_p, comm, sw = _deals_for_position(pos_ticket)
            if close_deals:
                last = max(close_deals, key=lambda d: int(getattr(d, "time", 0) or 0))
                tclose = int(getattr(last, "time", 0) or 0)
                reward = round(net_p + comm + sw, 2)
                ep, cp = _entry_close_from_deals(deals)
                filled_volume = _entry_volume_from_deals(deals)
                ts_close = (
                    datetime.fromtimestamp(tclose, tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")
                    if tclose
                    else _utc_now_iso()
                )
                close_updates = {
                    "closed_at_utc": ts_close,
                    "closed_at_ist": ts_close,
                    "reward_usd": reward,
                    "win_loss": _win_loss_label(
                        reward,
                        ep,
                        cp,
                        symbol=symbol,
                        close_reason=int(getattr(last, "reason", -1) or -1),
                    ),
                    "status": "CLOSED",
                }
                if filled_volume is not None:
                    close_updates["lot_size"] = filled_volume
                repo.update_trade_row(
                    log_id,
                    close_updates,
                )
                return True

            if recheck_terminal:
                all_pos = mt5.positions_get() or ()
                has_pos = any(int(getattr(p, "magic", 0) or 0) == int(trade_magic) for p in all_pos)
                all_pend = mt5.orders_get() or ()
                has_pend = any(int(getattr(o, "magic", 0) or 0) == int(trade_magic) for o in all_pend)
                if not has_pos and not has_pend:
                    sym_info = mt5.symbol_info(symbol)
                    if sym_info is None:
                        now_ts = _utc_now_iso()
                        repo.update_trade_row(
                            log_id,
                            {
                                "status": "CLOSED",
                                "win_loss": str(row.get("win_loss") or "CLOSED"),
                                "closed_at_utc": row.get("closed_at_utc") or now_ts,
                                "closed_at_ist": row.get("closed_at_ist") or now_ts,
                            },
                        )
                        return True
            return False

        hint = entry_target_hint
        if hint is None:
            try:
                hint = float(row.get("entry_target_price") or 0)
            except (TypeError, ValueError):
                hint = 0.0

        if order_ticket:
            orders = mt5.orders_get(symbol=symbol) or []
            pend = next((o for o in orders if int(o.ticket) == order_ticket), None)
            if pend is not None:
                repo.update_trade_row(log_id, _pending_order_updates(pend))
                return False

        if order_ticket:
            tu = _terminal_updates_for_vanished_pending(
                symbol, trade_magic, order_ticket, float(hint or 0)
            )
            if tu:
                repo.update_trade_row(log_id, tu)
                st = str(tu.get("status") or "")
                return st in ("CLOSED", "REMOVED", "EXPIRED", "REJECTED")

        positions = mt5.positions_get(symbol=symbol) or []
        cands = [p for p in positions if int(p.magic) == int(trade_magic)]
        if cands:
            best = None
            best_d = None
            for p in cands:
                d = abs(float(p.price_open) - float(hint)) if hint else 0.0
                if best is None or d < best_d:
                    best = p
                    best_d = d
            if best is not None:
                repo.update_trade_row(log_id, _live_position_updates(best))
                return False

        _history_select_recent()
        end = datetime.now(timezone.utc) + timedelta(days=1)
        start = end - timedelta(days=180)
        all_deals = mt5.history_deals_get(start, end) or []
        magic_deals = [
            d for d in all_deals
            if int(getattr(d, "magic", 0) or 0) == int(trade_magic)
            and str(getattr(d, "symbol", "")) == symbol
        ]
        if magic_deals:
            same_magic_rows = repo.list_trade_rows_by_magic(symbol, trade_magic)
            magic_position_ids = {
                int(getattr(d, "position_id", 0) or 0)
                for d in magic_deals
                if int(getattr(d, "position_id", 0) or 0) > 0
            }
            if len(same_magic_rows) > 1 and len(magic_position_ids) > 1:
                return False

            close_deals = _closing_deals(list(magic_deals))
            if not close_deals:
                return False
            profit = sum(float(getattr(d, "profit", 0) or 0) for d in close_deals)
            commission = sum(float(getattr(d, "commission", 0) or 0) for d in magic_deals)
            swap = sum(float(getattr(d, "swap", 0) or 0) for d in magic_deals)
            last_deal = max(close_deals, key=lambda d: int(getattr(d, "time", 0) or 0))
            tclose = int(getattr(last_deal, "time", 0) or 0)
            reward = round(profit + commission + swap, 2)
            pid = int(getattr(last_deal, "position_id", 0) or 0)
            ep, cp = _entry_close_from_deals(magic_deals)
            filled_volume = _entry_volume_from_deals(magic_deals)
            ts_close = (
                datetime.fromtimestamp(tclose, tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")
                if tclose
                else _utc_now_iso()
            )
            updates = {
                "reward_usd": reward,
                "win_loss": _win_loss_label(
                    reward,
                    ep,
                    cp,
                    symbol=symbol,
                    close_reason=int(getattr(last_deal, "reason", -1) or -1),
                ),
                "status": "CLOSED",
                "closed_at_utc": ts_close,
                "closed_at_ist": ts_close,
            }
            if pid:
                updates["position_ticket"] = str(pid)
            if filled_volume is not None:
                updates["lot_size"] = filled_volume
            repo.update_trade_row(log_id, updates)
            return True

        return False


def mark_tp1_post_management(
    log_ids: List[str],
    symbol: str,
    trade_magic: int,
) -> None:
    if not TRADE_ANALYTICS_ENABLED or not log_ids:
        return
    for lid in log_ids:
        if not lid:
            continue
        update_trade_row(lid, {"status": "TP1_MANAGED"})
        try:
            refresh_row_from_mt5(lid, symbol, trade_magic)
        except Exception as exc:
            print(f"WARNING: analytics refresh after TP1 ({lid}): {exc}")


def start_trade_sync_watchdog(
    log_ids: List[str],
    symbol: str,
    trade_magic: int,
    hints: Optional[Dict[str, float]] = None,
    duration_sec: float = 7200.0,
    interval_sec: float = 45.0,
) -> None:
    """Background: refresh DB rows until CLOSED or timeout."""
    if not TRADE_ANALYTICS_ENABLED or not log_ids:
        return
    hints = hints or {}
    ids = [x for x in log_ids if x]

    def run():
        t0 = time.time()
        while time.time() - t0 < duration_sec:
            time.sleep(interval_sec)
            all_done = True
            for lid in ids:
                try:
                    hint = hints.get(lid)
                    done = refresh_row_from_mt5(lid, symbol, trade_magic, entry_target_hint=hint)
                    if not done:
                        all_done = False
                except Exception as exc:
                    print(f"WARNING: trade analytics sync {lid}: {exc}")
                    all_done = False
            if all_done:
                break

    th = threading.Thread(target=run, name="trade-db-sync", daemon=True)
    th.start()
