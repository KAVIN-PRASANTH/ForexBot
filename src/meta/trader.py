"""
MetaTrader5 trading module
Handles MT5 initialization, order placement, and position management
"""
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

_IST = timezone(timedelta(hours=5, minutes=30))

import MetaTrader5 as mt5
from src.mt5_symbols import refresh_symbol_catalog, symbol_catalog_path

_TRADE_DONE = getattr(mt5, "TRADE_RETCODE_DONE", 10009)
_LOG_W = 56
_ORDER_SEND_RETRY_DELAYS_SEC = (0.2, 0.4, 0.8)
_MT5_WATCHDOG_POLL_SEC = 5.0
_MT5_RECONNECT_DELAY_SEC = 5.0
_MT5_RECONNECT_LOCK = threading.Lock()
_MT5_TRADE_OP_LOCK = threading.Lock()
_MT5_WATCHDOG_STARTED = False
_ACTIVE_TP1_MONITORS: set[tuple[str, int]] = set()
_ACTIVE_TP1_MONITORS_LOCK = threading.Lock()


@dataclass(frozen=True)
class PlaceTradeResult:
    """Outcome of ``place_trade`` for signal notebook / logging."""

    ok: bool
    reason: str = ""
    detail: str = ""
    tickets: Tuple[int, ...] = field(default_factory=tuple)


def _place_fail(reason: str, detail: str = "") -> PlaceTradeResult:
    return PlaceTradeResult(ok=False, reason=reason, detail=detail)


def _position_magic(p) -> int:
    return int(getattr(p, "magic", 0) or 0)


def _mt5_last_error():
    try:
        return mt5.last_error()
    except Exception:
        return None


def _mt5_connection_healthy() -> bool:
    try:
        return mt5.terminal_info() is not None and mt5.account_info() is not None
    except Exception:
        return False


def _reinitialize_mt5(log_prefix: str = "MT5") -> bool:
    with _MT5_RECONNECT_LOCK:
        if _mt5_connection_healthy():
            return True
        try:
            mt5.shutdown()
        except Exception:
            pass
        try:
            ok = bool(mt5.initialize())
        except Exception:
            ok = False
        if ok and _mt5_connection_healthy():
            try:
                count = refresh_symbol_catalog()
                print(
                    f"MT5 symbol cache refreshed: {count} symbols -> "
                    f"{symbol_catalog_path()}"
                )
            except Exception as exc:
                print(f"⚠️ MT5 symbol cache refresh failed: {exc}")
            print(f"✅ {log_prefix}: connection restored")
            return True
        print(f"⚠️ {log_prefix}: reconnect failed: {_mt5_last_error()}")
        return False


def _ensure_mt5_connection(context: str = "", notify=None) -> bool:
    if _mt5_connection_healthy():
        return True
    prefix = f"{context}: " if context else ""
    print(f"⚠️ {prefix}MT5 connection unavailable; attempting reconnect...")
    ok = _reinitialize_mt5("MT5")
    if notify and not ok:
        notify(
            "⚠️ MT5 connection lost and reconnect failed. "
            "The bot will keep retrying automatically once MT5 is back."
        )
    return ok


def _wait_for_mt5_connection(context: str = "", notify=None) -> None:
    """Keep retrying until MT5 is reachable again."""
    warned = False
    while not _ensure_mt5_connection(context, notify):
        if not warned:
            prefix = f"{context}: " if context else ""
            print(f"⚠️ {prefix}waiting for MT5 connection to recover...")
            warned = True
        time.sleep(_MT5_RECONNECT_DELAY_SEC)


def _start_mt5_watchdog() -> None:
    global _MT5_WATCHDOG_STARTED
    if _MT5_WATCHDOG_STARTED:
        return
    _MT5_WATCHDOG_STARTED = True

    def run() -> None:
        warned_down = False
        while True:
            if _mt5_connection_healthy():
                warned_down = False
                time.sleep(_MT5_WATCHDOG_POLL_SEC)
                continue
            if not warned_down:
                print("⚠️ MT5 connection lost; watchdog is retrying...")
                warned_down = True
            if _reinitialize_mt5("MT5 watchdog"):
                warned_down = False
            time.sleep(_MT5_RECONNECT_DELAY_SEC)

    threading.Thread(
        target=run,
        name="mt5-connection-watchdog",
        daemon=True,
    ).start()


def _mt5_symbol_select(symbol: str, enable: bool = True, *, context: str = "", notify=None) -> bool:
    if mt5.symbol_select(symbol, enable):
        return True
    if not _ensure_mt5_connection(f"{context} symbol_select {symbol}".strip(), notify):
        return False
    return bool(mt5.symbol_select(symbol, enable))


def _mt5_symbol_info_tick(symbol: str, *, context: str = "", notify=None):
    tick = mt5.symbol_info_tick(symbol)
    if tick is not None:
        return tick
    _mt5_symbol_select(symbol, True, context=context, notify=notify)
    tick = mt5.symbol_info_tick(symbol)
    if tick is not None:
        return tick
    if not _ensure_mt5_connection(f"{context} tick {symbol}".strip(), notify):
        return None
    _mt5_symbol_select(symbol, True, context=context, notify=notify)
    return mt5.symbol_info_tick(symbol)


def _mt5_symbol_info(symbol: str, *, context: str = "", notify=None):
    info = mt5.symbol_info(symbol)
    if info is not None:
        return info
    if not _ensure_mt5_connection(f"{context} symbol info {symbol}".strip(), notify):
        return None
    return mt5.symbol_info(symbol)


def _mt5_orders_get(*, symbol=None, context: str = "", notify=None):
    orders = mt5.orders_get(symbol=symbol)
    if orders is not None:
        return orders
    if not _ensure_mt5_connection(f"{context} orders_get".strip(), notify):
        return None
    return mt5.orders_get(symbol=symbol)


def _mt5_positions_get(*, symbol=None, ticket=None, context: str = "", notify=None):
    # Do not pass ticket=None into positions_get: MetaTrader5 reports
    # (-2, 'Invalid "ticket" argument') and returns None, which breaks TP1/BE.
    if ticket is not None:
        positions = mt5.positions_get(ticket=ticket)
    elif symbol is not None:
        positions = mt5.positions_get(symbol=symbol)
    else:
        positions = mt5.positions_get()
    if positions is not None:
        return positions
    if not _ensure_mt5_connection(f"{context} positions_get".strip(), notify):
        return None
    if ticket is not None:
        return mt5.positions_get(ticket=ticket)
    if symbol is not None:
        return mt5.positions_get(symbol=symbol)
    return mt5.positions_get()


def _tp1_price_touching(symbol: str, action: str, tick, tp1: float) -> bool:
    """
    Use the same side of the quote that MT5 uses to evaluate TP on a position:
    long TP when bid >= tp; short TP when ask <= tp.
    """
    info = _mt5_symbol_info(symbol, context="TP1 price check")
    pt = float(getattr(info, "point", 0) or 0) if info is not None else 0.0
    if pt <= 0:
        pt = 0.01
    eps = pt * 0.5
    tpv = float(tp1)
    if action == "BUY":
        return float(tick.bid) >= tpv - eps
    return float(tick.ask) <= tpv + eps


def _is_eliz_signal(signal: dict) -> bool:
    return str(signal.get("source") or "").upper() == "ELIZFXACADEMY"


def _eliz_tp1_level(signal: dict) -> Optional[float]:
    tps = list(signal.get("tp") or [])
    if not tps:
        return None
    try:
        return float(tps[0])
    except (TypeError, ValueError):
        return None


def _resolve_tp1_monitor_level(
    signal: dict,
    *,
    multi_legs: bool,
    tps: list,
) -> Optional[float]:
    """
    TP level for the post-place TP1 monitor thread.

    Eliz alert (single line, no explicit BUY/SELL LIMIT): monitor the temp TP
    immediately — full format may never arrive. Explicit limit alerts wait for
    full format so the real TP can be applied first.
    """
    if signal.get("eliz_awaiting_levels"):
        if signal.get("eliz_explicit_limit"):
            return None
        return _eliz_tp1_level(signal)
    if multi_legs and (signal.get("tp") or []):
        try:
            return float(signal["tp"][0])
        except (TypeError, ValueError):
            return None
    if tps:
        try:
            return float(tps[0])
        except (TypeError, ValueError):
            return None
    return None


def _has_pending_for_magic(symbol: str, trade_magic: int) -> bool:
    pend = _mt5_orders_get(symbol=symbol, context="Eliz pending probe")
    if not pend:
        return False
    magic = int(trade_magic)
    return any(int(getattr(o, "magic", 0) or 0) == magic for o in pend)


def _has_position_for_magic(symbol: str, trade_magic: int, notify=None) -> bool:
    positions = _mt5_positions_get(
        symbol=symbol, context="position magic probe", notify=notify
    ) or []
    magic = int(trade_magic)
    return any(int(_position_magic(p)) == magic for p in positions)


def eliz_pending_still_live(
    symbol: str,
    trade_magic: int,
    notify=None,
) -> tuple[bool, bool]:
    """
    Return ``(is_live, mt5_checked)`` for an Eliz alert still on MT5.

    When ``mt5_checked`` is False (no connection), callers should keep the
    in-memory pending row and let the update path try MT5 directly.
    """
    if not _ensure_mt5_connection("eliz pending live check", notify):
        return False, False

    sym = str(symbol or "").strip()
    if not sym:
        return False, False

    magic = int(trade_magic)
    live = _has_pending_for_magic(sym, magic) or _has_position_for_magic(
        sym, magic, notify=notify
    )
    return live, True


def cancel_unfilled_pendings_for_new_signal(
    symbol: str,
    action: str,
    source: str,
    notify=None,
) -> list[int]:
    """
    Cancel unfilled pending orders when a new signal replaces a prior setup.

    Only orders managed by this bot for the same ``source`` and side are
    considered. Open positions for the same magic are left intact.
    """
    from src.signal_magic import is_magic_for_source

    if not _ensure_mt5_connection("new-signal pending cancel", notify):
        return []

    sym = str(symbol or "").strip()
    if not sym or not _mt5_symbol_select(
        sym, True, context="new-signal pending cancel", notify=notify
    ):
        return []

    side = str(action or "").strip().upper()
    signal_source = str(source or "")
    orders = _mt5_orders_get(
        symbol=sym, context="new-signal pending cancel", notify=notify
    ) or []

    pending_magics: set[int] = set()
    for order in orders:
        magic = int(getattr(order, "magic", 0) or 0)
        if not is_magic_for_source(magic, signal_source):
            continue
        item_side = _eliz_item_side(order, "order")
        if item_side and item_side != side:
            continue
        pending_magics.add(magic)

    cancelled_magics: list[int] = []
    label = signal_source or "signal"
    for magic in sorted(pending_magics):
        if _has_position_for_magic(sym, magic, notify=notify):
            continue
        removed = cancel_pending_orders_for_signal(sym, magic, notify)
        if removed > 0:
            cancelled_magics.append(magic)
            print(
                f"[{label}] new signal — cancelled {removed} unfilled pending(s) "
                f"for magic {magic}"
            )
    return cancelled_magics


def cancel_eliz_unfilled_pendings_for_new_alert(
    symbol: str,
    action: str,
    notify=None,
) -> list[int]:
    """Backward-compatible wrapper for Eliz alert replacement."""
    return cancel_unfilled_pendings_for_new_signal(
        symbol, action, "ELIZFXACADEMY", notify
    )


def _cancel_eliz_pending_if_tp1_already_reached(
    signal: dict,
    symbol: str,
    action: str,
    trade_magic: int,
    tick,
    notify,
    *,
    context: str,
) -> int:
    """Remove unfilled Eliz pending entry when Target 1 is already in play."""
    if not _is_eliz_signal(signal):
        return 0
    order_type = str(signal.get("order_type") or "").upper()
    if order_type == "MARKET":
        return 0
    tp1 = _eliz_tp1_level(signal)
    if tp1 is None or tick is None:
        return 0
    if not _has_pending_for_magic(symbol, trade_magic):
        return 0
    if not _tp1_price_touching(symbol, action, tick, tp1):
        return 0
    print(f"[Eliz] {context}: TP1 {tp1} already reached — cancelling pending order")
    removed = cancel_pending_orders_for_signal(symbol, trade_magic, notify)
    if notify and removed:
        notify("🎯 Eliz: Target 1 already reached — cancelled unfilled pending order")
    return removed


from src.analytics import (
    append_trade_row,
    find_log_ids_by_magic,
    list_active_trade_rows,
    list_recent_trade_rows,
    mark_tp1_post_management,
    new_log_id,
    refresh_row_from_mt5,
    start_trade_sync_watchdog,
)
from src.config.settings import (
    FIXED_RISK_USD,
    TRADE_ANALYTICS_ENABLED,
)
from src.mt5_prices import current_price_for_action
from src.risk_management import estimate_actual_risk, resolve_trade_lot
from src.risk_management.entry_validator import (
    EntryZoneResult,
    OrderType,
    validate_entry_zone,
)
from src.signal_magic import default_magic_for_source, trade_group_magic
from src.signal_display import format_entry_zone_text


def _telegram_approved_market_entry(signal: dict) -> bool:
    return (
        signal.get("order_type") == "MARKET"
        and signal.get("execution_price") is not None
    )


def _telegram_approved_entry(signal: dict) -> bool:
    ot = str(signal.get("order_type") or "").upper()
    return ot in ("LIMIT", "PENDING", "MARKET") and signal.get("execution_price") is not None


def _entry_execution_plan(signal: dict, current_price: float):
    if _telegram_approved_entry(signal):
        ot_str = signal.get("order_type")
        ot_enum = (
            OrderType.MARKET
            if ot_str == "MARKET"
            else OrderType.LIMIT
            if ot_str == "LIMIT"
            else OrderType.PENDING
        )
        return EntryZoneResult(
            is_valid=True,
            order_type=ot_enum,
            entry_price=float(signal["execution_price"]),
            current_price=float(current_price),
            price_status=str(signal.get("price_status") or ""),
            message="",
            reason="",
        )
    return validate_entry_zone(signal)


def _tp_levels_for_monitor(signal: dict) -> Tuple[Optional[float], Optional[float]]:
    tps = signal.get("tp") or []
    if not tps:
        return None, None
    tp_be = float(tps[0])
    tp_cancel = float(tps[1]) if len(tps) > 1 else tp_be
    return tp_be, tp_cancel


def _recover_log_ids_for_magic(symbol: str, magic: int) -> List[str]:
    try:
        return find_log_ids_by_magic(symbol, int(magic))
    except Exception:
        return []


def _analytics_context_for_trade(signal: dict) -> Optional[Dict[str, Any]]:
    if not TRADE_ANALYTICS_ENABLED:
        return None
    risk = (
        signal.get("lot_risk_usd")
        if signal.get("lot_risk_usd") is not None
        else signal.get("lot_target_risk_usd") or signal.get("risk_usd") or FIXED_RISK_USD
    )
    return {
        "channel_name": signal.get("channel_name", "") or "",
        "trade_magic": signal.get("trade_group_magic", ""),
        "lot_risk_usd": risk,
        "action": signal.get("action", ""),
    }


def _group_action(rows: List[Dict[str, Any]]) -> str:
    for row in rows:
        action = str(row.get("action") or "").strip().upper()
        if action in {"BUY", "SELL"}:
            return action
    return ""


def _live_positions_and_orders_for_magic(
    symbol: str,
    trade_magic: int,
    *,
    context: str = "",
    notify=None,
):
    positions = _mt5_positions_get(symbol=symbol, context=context, notify=notify)
    if positions is None:
        positions = _mt5_positions_get(context=f"{context} account fallback", notify=notify)
    orders = _mt5_orders_get(symbol=symbol, context=context, notify=notify)
    if orders is None:
        orders = _mt5_orders_get(context=f"{context} account fallback", notify=notify)
    magic = int(trade_magic)
    live_positions = [p for p in (positions or []) if _position_magic(p) == magic]
    live_orders = [o for o in (orders or []) if int(getattr(o, "magic", 0) or 0) == magic]
    return live_positions, live_orders


def _infer_tp1_from_live_mt5(
    symbol: str,
    action: str,
    trade_magic: int,
    *,
    notify=None,
) -> Optional[float]:
    """
    Infer the first take-profit from current MT5 state for restart recovery.

    For a BUY, TP1 is the nearest TP above entry => the minimum live TP.
    For a SELL, TP1 is the nearest TP below entry => the maximum live TP.
    """
    live_positions, live_orders = _live_positions_and_orders_for_magic(
        symbol,
        trade_magic,
        context="TP1 recovery probe",
        notify=notify,
    )
    tps: List[float] = []
    for item in [*live_positions, *live_orders]:
        try:
            tp = float(getattr(item, "tp", 0) or 0)
        except (TypeError, ValueError):
            tp = 0.0
        if tp > 0:
            tps.append(tp)
    if not tps:
        return None
    if str(action or "").upper() == "BUY":
        return min(tps)
    return max(tps)


def _start_tp1_monitor_thread(
    symbol: str,
    tp1,
    action,
    notify,
    trade_magic: int,
    recorded_mt5_tickets: List[int],
    *,
    wait_for_first_position: bool = False,
    analytics_log_ids: Optional[List[str]] = None,
    source: str = "live",
    skip_tp1_precancel: bool = False,
) -> bool:
    """
    Start one TP1 monitor per (symbol, magic). Duplicate starts are ignored so
    runtime recovery and live placement can coexist safely.
    """
    key = (str(symbol or "").upper(), int(trade_magic))
    with _ACTIVE_TP1_MONITORS_LOCK:
        if key in _ACTIVE_TP1_MONITORS:
            print(f"[TP1] monitor already active for {key[0]} magic {key[1]} ({source})")
            return False
        _ACTIVE_TP1_MONITORS.add(key)

    def run() -> None:
        try:
            monitor_tp1(
                symbol,
                tp1,
                action,
                notify,
                trade_magic,
                list(recorded_mt5_tickets),
                wait_for_first_position=wait_for_first_position,
                analytics_log_ids=list(analytics_log_ids or []),
                skip_tp1_precancel=skip_tp1_precancel,
            )
        finally:
            with _ACTIVE_TP1_MONITORS_LOCK:
                _ACTIVE_TP1_MONITORS.discard(key)

    threading.Thread(
        target=run,
        name=f"tp1-{key[0]}-{key[1]}",
        daemon=True,
    ).start()
    return True


def recover_runtime_tracking_after_restart(notify=None) -> None:
    """
    Rebuild analytics watchdogs and TP1 monitors for live MT5 trades already
    present when the process starts.
    """
    if not TRADE_ANALYTICS_ENABLED:
        return

    try:
        rows = list_active_trade_rows()
    except Exception as exc:
        print(f"⚠️ Runtime recovery: failed to load active analytics rows: {exc}")
        return

    if not rows:
        return

    grouped: Dict[Tuple[str, int], Dict[str, Any]] = {}
    for row in rows:
        symbol = str(row.get("symbol") or "").strip()
        magic_raw = row.get("trade_magic")
        if not symbol or magic_raw in (None, ""):
            continue
        try:
            magic = int(magic_raw)
        except (TypeError, ValueError):
            continue
        key = (symbol, magic)
        grp = grouped.setdefault(
            key,
            {
                "log_ids": [],
                "hints": {},
                "statuses": set(),
                "rows": [],
            },
        )
        lid = str(row.get("log_id") or "").strip()
        if lid:
            grp["log_ids"].append(lid)
            try:
                hint = float(row.get("entry_target_price") or 0)
            except (TypeError, ValueError):
                hint = 0.0
            if hint > 0:
                grp["hints"][lid] = hint
        grp["statuses"].add(str(row.get("status") or "").upper())
        grp["rows"].append(dict(row))

    recovered_watchdogs = 0
    recovered_tp1_monitors = 0

    for (symbol, magic), grp in grouped.items():
        log_ids = [x for x in grp["log_ids"] if x]
        if not log_ids:
            continue
        try:
            start_trade_sync_watchdog(log_ids, symbol, magic, hints=grp["hints"])
            recovered_watchdogs += 1
        except Exception as exc:
            print(f"⚠️ Runtime recovery watchdog {symbol}/{magic}: {exc}")

        if "TP1_MANAGED" in grp["statuses"]:
            continue

        action = _group_action(grp.get("rows") or [])
        if action not in {"BUY", "SELL"}:
            continue

        live_positions, live_orders = _live_positions_and_orders_for_magic(
            symbol,
            magic,
            context="runtime recovery live state",
            notify=notify,
        )
        if not live_positions and not live_orders:
            continue

        tp1 = _infer_tp1_from_live_mt5(symbol, action, magic, notify=notify)
        if tp1 is None:
            print(f"⚠️ Runtime recovery TP1 {symbol}/{magic}: no live TP found in MT5 state")
            continue

        try:
            started = _start_tp1_monitor_thread(
                symbol,
                tp1,
                action,
                notify,
                magic,
                [],
                wait_for_first_position=not bool(live_positions),
                analytics_log_ids=log_ids,
                source="recovery",
            )
            if started:
                recovered_tp1_monitors += 1
        except Exception as exc:
            print(f"⚠️ Runtime recovery TP1 monitor {symbol}/{magic}: {exc}")

    if recovered_watchdogs or recovered_tp1_monitors:
        print()
        print(
            "Runtime recovery: resumed "
            f"{recovered_watchdogs} trade watchdog(s) and "
            f"{recovered_tp1_monitors} TP1 monitor(s) from analytics state."
        )


def reconcile_recent_trade_history_after_restart(max_age_days: float = 7.0) -> None:
    """
    Recheck recent rows against MT5 on startup so closed PnL / tickets are
    corrected after code fixes or interrupted runtime tracking.
    """
    if not TRADE_ANALYTICS_ENABLED:
        return
    try:
        rows = list_recent_trade_rows(max_age_days=max_age_days)
    except Exception as exc:
        print(f"WARNING: analytics reconcile load failed: {exc}")
        return

    repaired = 0
    for row in rows:
        lid = str(row.get("log_id") or "").strip()
        symbol = str(row.get("symbol") or "").strip()
        try:
            magic = int(row.get("trade_magic") or 0)
        except (TypeError, ValueError):
            magic = 0
        if not lid or not symbol or not magic:
            continue
        try:
            hint = float(row.get("entry_target_price") or 0)
        except (TypeError, ValueError):
            hint = 0.0
        try:
            refresh_row_from_mt5(
                lid,
                symbol,
                magic,
                entry_target_hint=hint,
                recheck_terminal=True,
            )
            repaired += 1
        except Exception as exc:
            print(f"WARNING: analytics reconcile row {lid}: {exc}")

    if repaired:
        print(f"Analytics reconcile: rechecked {repaired} recent trade row(s) from MT5.")


def init_mt5():
    """Initialize MetaTrader5 connection"""
    if not mt5.initialize():
        print("❌ MT5 init failed:", mt5.last_error())
        return False

    try:
        count = refresh_symbol_catalog()
        print(f"MT5 symbol cache refreshed: {count} symbols -> {symbol_catalog_path()}")
    except Exception as exc:
        print(f"⚠️ MT5 symbol cache refresh failed: {exc}")

    print("✅ MT5 Connected (LIVE)")
    _start_mt5_watchdog()
    reconcile_recent_trade_history_after_restart()
    recover_runtime_tracking_after_restart()
    return True


def _first_leg_price(signal: dict) -> float:
    """Single entry for all distributed TPs: first quoted price in the message (chart order)."""
    action = signal["action"]
    entry_min = float(signal["entry_min"])
    entry_max = float(signal["entry_max"])
    qf = signal.get("entry_quote_first")
    if qf is not None:
        return float(qf)
    return entry_min if action == "BUY" else entry_max


def _multi_legs_from_tps(signal: dict) -> Optional[List[Tuple[float, float]]]:
    """
    One leg per numeric TP, all at the first quoted entry price.
    No hardcoded cap — the number of trades equals the number of TPs the
    signal provides.  Risk distribution (fixed total / N legs) is handled
    by the caller.
    """
    entry_min = float(signal["entry_min"])
    entry_max = float(signal["entry_max"])
    tps = signal.get("tp") or []
    if not tps or entry_min > entry_max:
        return None
    if entry_min == entry_max:
        first = entry_min
    else:
        first = _first_leg_price(signal)
    return [(first, float(tp)) for tp in tps]


def _resolve_multi_legs(signal: dict) -> Optional[List[Tuple[float, float]]]:
    """Build one (entry, tp) leg per numeric TP. All legs share the same entry/SL."""
    em = signal.get("entry_min")
    ex = signal.get("entry_max")
    if em is None or ex is None:
        return None
    return _multi_legs_from_tps(signal)


def _leg_signal_base(signal: dict) -> dict:
    out = {
        k: v
        for k, v in signal.items()
        if k not in ("execution_price", "order_type", "price_status")
    }
    return out


def _mt5_type_and_price(action: str, order_type_str: str, entry_price: float, current_price: float):
    """
    Map logical order type to MT5 pending types.

    BUY: current_price is ASK. Buy limit must be *below* ask; at/above ask → buy stop.
    SELL: current_price is BID. Sell limit must be *above* bid; at/below bid → sell stop.
    Otherwise brokers return retcode 10015 Invalid price.
    """
    if order_type_str == "MARKET":
        if action == "BUY":
            return mt5.ORDER_TYPE_BUY, current_price
        return mt5.ORDER_TYPE_SELL, current_price
    if order_type_str in ("LIMIT", "PENDING"):
        if action == "BUY":
            if entry_price < current_price:
                return mt5.ORDER_TYPE_BUY_LIMIT, entry_price
            return mt5.ORDER_TYPE_BUY_STOP, entry_price
        if entry_price > current_price:
            return mt5.ORDER_TYPE_SELL_LIMIT, entry_price
        return mt5.ORDER_TYPE_SELL_STOP, entry_price
    if action == "BUY":
        ot = mt5.ORDER_TYPE_BUY_LIMIT if entry_price < current_price else mt5.ORDER_TYPE_BUY_STOP
    else:
        ot = mt5.ORDER_TYPE_SELL_LIMIT if entry_price > current_price else mt5.ORDER_TYPE_SELL_STOP
    return ot, entry_price


def _normalize_order_price(symbol: str, price: float) -> float:
    info = _mt5_symbol_info(symbol, context="normalize price")
    if info is None:
        return round(price, 5)
    d = int(getattr(info, "digits", 0) or 5)
    return round(price, d)


def _round_sl_tp(symbol: str, sl: float, tp: float) -> tuple[float, float]:
    """Round SL/TP to the broker symbol's price precision."""
    return _normalize_order_price(symbol, sl), _normalize_order_price(symbol, tp)


def _mt5_pending_label(mt_type: int) -> str:
    mapping = {
        getattr(mt5, "ORDER_TYPE_BUY_LIMIT", 2): "BUY_LIMIT",
        getattr(mt5, "ORDER_TYPE_SELL_LIMIT", 3): "SELL_LIMIT",
        getattr(mt5, "ORDER_TYPE_BUY_STOP", 4): "BUY_STOP",
        getattr(mt5, "ORDER_TYPE_SELL_STOP", 5): "SELL_STOP",
    }
    return mapping.get(mt_type, f"type_{mt_type}")


_SYMBOL_FILLING_FOK = 1
_SYMBOL_FILLING_IOC = 2
_SYMBOL_FILLING_RETURN = 4

_TRADE_RETCODE_INVALID_FILL = int(getattr(mt5, "TRADE_RETCODE_INVALID_FILL", 10030))


def _valid_order_filling_modes() -> tuple[int, ...]:
    return (
        int(getattr(mt5, "ORDER_FILLING_FOK", 0)),
        int(getattr(mt5, "ORDER_FILLING_IOC", 1)),
        int(getattr(mt5, "ORDER_FILLING_RETURN", 2)),
    )


def _resolve_type_filling(symbol_info: Any = None, raw_mode: Any = None) -> int:
    """
    Map symbol filling_mode (often a bitmask) to one ORDER_FILLING_* value.
    Passing the raw bitmask to order_send causes retcode 10030 on many brokers.
    """
    valid = set(_valid_order_filling_modes())
    if raw_mode is None and symbol_info is not None:
        raw_mode = getattr(symbol_info, "filling_mode", None)
        if raw_mode is None:
            raw_mode = getattr(symbol_info, "order_filling_mode", None)
    try:
        flags = int(raw_mode)
    except (TypeError, ValueError):
        flags = 0

    # symbol_info.filling_mode uses SYMBOL_FILLING_* flags (1, 2, 4), not ORDER_FILLING_*.
    # Value 2 means IOC flag, not ORDER_FILLING_RETURN (also 2) — decode bitmask first.
    if flags & _SYMBOL_FILLING_RETURN:
        return int(getattr(mt5, "ORDER_FILLING_RETURN", 2))
    if flags & _SYMBOL_FILLING_IOC:
        return int(getattr(mt5, "ORDER_FILLING_IOC", 1))
    if flags & _SYMBOL_FILLING_FOK:
        return int(getattr(mt5, "ORDER_FILLING_FOK", 0))
    if flags in valid:
        return flags
    return int(getattr(mt5, "ORDER_FILLING_IOC", 1))


def _filling_mode_fallbacks(primary: int) -> list[int]:
    order = list(_valid_order_filling_modes())
    if primary in order:
        order.remove(primary)
        order.insert(0, primary)
    else:
        order.insert(0, primary)
    seen: set[int] = set()
    out: list[int] = []
    for mode in order:
        if mode not in seen:
            seen.add(mode)
            out.append(mode)
    return out


def _normalize_pending_filling_mode(filling_mode: Any, symbol_info: Any = None) -> int:
    """Backward-compatible wrapper around _resolve_type_filling."""
    return _resolve_type_filling(symbol_info, filling_mode)


def _mt5_safe_comment(leg_label: str, price_status: str) -> str:
    """
    Some MT5 setups reject longer/free-form comments on order_send. Keep comments
    short, ASCII-only, and within a conservative broker-safe length.
    """
    label = str(leg_label or "").strip()
    status = str(price_status or "").strip()
    text = f"{label}|{status}" if status else label
    safe = "".join(ch for ch in text if 32 <= ord(ch) < 127)
    safe = safe[:24].strip()
    return safe or "FXBOT"


def _tickets_from_order_send_result(result) -> List[int]:
    """Collect MT5 order/deal tickets from a successful order_send (for SL scope)."""
    if result is None:
        return []
    out: List[int] = []
    o = int(getattr(result, "order", 0) or 0)
    if o > 0:
        out.append(o)
    d = int(getattr(result, "deal", 0) or 0)
    if d > 0 and d not in out:
        out.append(d)
    return out


def _order_send_with_retry(request: Dict[str, Any]):
    """
    MT5 occasionally returns None transiently, especially when several trade
    operations happen back-to-back. Serialize trade operations and retry a few
    times before giving up.
    """
    last_err = None
    _ensure_mt5_connection("before order_send")
    for attempt, delay_sec in enumerate((0.0, *_ORDER_SEND_RETRY_DELAYS_SEC), start=1):
        if delay_sec > 0:
            time.sleep(delay_sec)
        if not _ensure_mt5_connection(f"order_send attempt {attempt}"):
            last_err = _mt5_last_error()
            continue
        with _MT5_TRADE_OP_LOCK:
            result = mt5.order_send(request)
        if result is not None:
            return result, last_err, attempt
        last_err = _mt5_last_error()
    return None, last_err, len((0.0, *_ORDER_SEND_RETRY_DELAYS_SEC))


def _send_single_order(
    symbol,
    lot_size,
    sl,
    tp,
    action,
    order_type_str,
    price,
    current_price,
    filling_mode,
    price_status,
    leg_label: str,
    notify,
    trade_magic: int,
    analytics_ctx: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, List[int], str, float, bool]:
    mt_type, use_price = _mt5_type_and_price(action, order_type_str, price, current_price)
    use_price = _normalize_order_price(symbol, use_price)
    pending_label = _mt5_pending_label(mt_type)
    pending = mt_type in (
        mt5.ORDER_TYPE_BUY_LIMIT,
        mt5.ORDER_TYPE_BUY_STOP,
        mt5.ORDER_TYPE_SELL_LIMIT,
        mt5.ORDER_TYPE_SELL_STOP,
    )
    request_action = mt5.TRADE_ACTION_PENDING if pending else mt5.TRADE_ACTION_DEAL
    sym_info = _mt5_symbol_info(symbol, context="order filling")
    primary_fill = _resolve_type_filling(sym_info, filling_mode)
    request = {
        "action": request_action,
        "symbol": symbol,
        "volume": lot_size,
        "type": mt_type,
        "price": use_price,
        "sl": sl,
        "tp": tp,
        "deviation": 10,
        "magic": trade_magic,
        "comment": _mt5_safe_comment(leg_label, price_status),
    }
    if request_action == mt5.TRADE_ACTION_PENDING:
        request["type_time"] = mt5.ORDER_TIME_GTC

    result = None
    last_err = None
    attempts_used = 0
    for fill_mode in _filling_mode_fallbacks(primary_fill):
        request["type_filling"] = fill_mode
        result, last_err, attempts_used = _order_send_with_retry(request)
        if result is not None and int(getattr(result, "retcode", -1)) != _TRADE_RETCODE_INVALID_FILL:
            break
    ok = result is not None and result.retcode == _TRADE_DONE
    tickets = _tickets_from_order_send_result(result) if ok else []
    rc = getattr(result, "retcode", None) if result is not None else None
    cmt = (getattr(result, "comment", "") or "")[:100]
    if ok:
        tk = ",".join(str(t) for t in tickets) if tickets else "-"
        extra = f" | retries {attempts_used - 1}" if attempts_used > 1 else ""
        print(f"   {leg_label}: OK {pending_label} @ {use_price} | tickets {tk}{extra}")
    else:
        if result is None:
            err = f"no result | last_error={last_err!r}"
        else:
            err = cmt or str(result)
        print(f"   {leg_label}: FAIL retcode={rc} | {err}")
        if notify:
            notify(f"❌ {leg_label} failed\n{err}\nretcode={getattr(result, 'retcode', '?')}")

    if notify and ok:
        tk = ", ".join(str(t) for t in tickets) if tickets else "n/a"
        notify(
            f"🚀 {leg_label}\nTP: {tp}\n{pending_label} @ {use_price}\nMT5 tickets: {tk}"
        )

    log_id = ""
    if analytics_ctx is not None:
        log_id = new_log_id()
        ts = datetime.now(_IST).strftime("%Y-%m-%d %H:%M:%S")
        otick = int(getattr(result, "order", 0) or 0) if result else 0
        st = "REJECTED"
        if ok:
            st = "PENDING" if pending else "OPEN"
        row = {
            "log_id": log_id,
            "placed_at_utc": ts,
            "placed_at_ist": ts,
            "symbol": symbol,
            "action": analytics_ctx.get("action", action),
            "channel_name": analytics_ctx.get("channel_name", ""),
            "risk_usd": analytics_ctx.get("lot_risk_usd", ""),
            "reward_usd": 0.0 if not ok else "",
            "lot_size": lot_size,
            "win_loss": "" if ok else "REJECTED",
            "closed_at_utc": "" if ok else ts,
            "closed_at_ist": "" if ok else ts,
            "trade_magic": int(analytics_ctx.get("trade_magic") or trade_magic),
            "position_ticket": "",
            # Excel stores large ints as floats/scientific — keep as string
            "order_ticket": str(int(otick)) if otick else "",
            "send_ok": ok,
            "status": st,
            "entry_target_price": float(use_price),
            "last_updated_utc": ts,
            "last_updated_ist": ts,
        }
        try:
            append_trade_row(row)
        except Exception as exc:
            print(f"⚠️ Trade analytics Excel append failed: {exc}")

    return order_type_str == "MARKET", tickets, log_id, float(use_price), ok

def place_trade(signal, notify=None):
    """
    Place one MT5 leg per numeric TP from the signal. All legs share the same
    entry and SL; lot is split via risk-based sizing earlier.
    """
    symbol = signal["symbol"]
    order_type_str = signal.get("order_type", "LIMIT")
    execution_price = signal.get("execution_price")
    price_status = signal.get("price_status", "UNKNOWN")
    sl = signal["sl"]
    action = signal["action"]
    source = signal.get("source", "")
    trade_magic = signal.get("trade_group_magic")
    if trade_magic is None:
        trade_magic = default_magic_for_source(source)
    trade_magic = int(trade_magic)

    if not _ensure_mt5_connection("place trade", notify):
        return _place_fail("mt5_connection", "MT5 connection unavailable")

    if not _mt5_symbol_select(symbol, True, context="place trade", notify=notify):
        print("❌ Symbol not found")
        if notify:
            notify("❌ Symbol not found in MT5")
        return _place_fail("mt5_symbol", f"Symbol {symbol!r} not found on MT5")

    tick = _mt5_symbol_info_tick(symbol, context="place trade", notify=notify)
    symbol_info = _mt5_symbol_info(symbol, context="place trade", notify=notify)
    current_price, price_source = current_price_for_action(action, tick, symbol_info)
    if current_price is None:
        print(f"❌ Failed to get usable market price for {symbol}")
        if notify:
            notify(f"❌ Failed to get usable market price for {symbol}")
        return _place_fail("mt5_price", f"No usable market price for {symbol}")

    if symbol_info is None:
        print(f"❌ Failed to get symbol info for {symbol}")
        if notify:
            notify(f"❌ Failed to get symbol info for {symbol}")
        return _place_fail("mt5_symbol_info", f"Could not load symbol info for {symbol}")
    if tick is None:
        print(f"⚠️ MT5 tick unavailable for {symbol}; using {price_source}={current_price}")
    elif price_source not in {"tick.ask", "tick.bid"}:
        print(f"⚠️ MT5 {price_source} used for {symbol}; primary tick side was unavailable/zero")

    filling_mode = getattr(symbol_info, "order_filling_mode", None)
    if filling_mode is None:
        filling_mode = getattr(symbol_info, "filling_mode", None)
    if filling_mode is None:
        filling_mode = mt5.ORDER_FILLING_IOC

    entry_min = signal.get("entry_min")
    entry_max = signal.get("entry_max")

    tps = list(signal.get("tp") or [])
    if not tps:
        print("❌ No TP in signal")
        if notify:
            notify("❌ Signal rejected: no take-profit price")
        return _place_fail("mt5_no_tp", "Signal has no take-profit level")

    multi_legs = _resolve_multi_legs(signal)

    print()
    print("▶ MT5 " + "─" * (_LOG_W - 5))
    print(
        f"   {symbol} {action} | {source or '-'} | magic {trade_magic}"
    )
    print(
        f"   zone {format_entry_zone_text(signal)} | mkt {current_price} | SL {sl}"
    )

    market_for_monitor = False
    monitor_tp = None
    recorded_mt5_tickets: List[int] = []
    recorded_log_ids: List[str] = []
    entry_hints: Dict[str, float] = {}
    target_risk_per_leg = float(signal.get("lot_target_risk_usd") or FIXED_RISK_USD)
    channel_name = signal.get("channel_name", "") or ""
    actx = _analytics_context_for_trade(signal)
    any_order_placed_ok = False
    if multi_legs:
        n_ml = len(multi_legs)
        print(f"   mode: multi-leg ×{n_ml}")
        base = _leg_signal_base(signal)

        # Validate once for all multi-leg channels so per-leg ticks do not flip
        # LIMIT↔STOP/MARKET or change entry price between legs.
        shared_er = validate_entry_zone(signal)
        if not shared_er.is_valid or shared_er.order_type == OrderType.INVALID:
            msg = f"{source} entry invalid: {shared_er.reason}"
            print(f"❌ {msg}")
            if notify:
                notify(f"❌ {msg}\n{shared_er.message}")
            return _place_fail(
                "mt5_entry",
                shared_er.reason or shared_er.message or msg,
            )
        print(
            f"   {source}: {shared_er.order_type.value} @ {shared_er.entry_price} "
            f"({shared_er.price_status})"
        )

        lot_signal = {
            **signal,
            "execution_price": shared_er.entry_price,
        }
        lot_result = resolve_trade_lot(
            lot_signal,
            channel_name=channel_name,
            risk_usd=target_risk_per_leg,
        )
        if not lot_result.can_place or lot_result.lot_size <= 0:
            reason = lot_result.reject_reason or "No valid lot size"
            msg = f"{source or 'trade'} lot sizing rejected: {reason}"
            print(f"❌ {msg}")
            if notify:
                notify(f"❌ {msg}")
            return _place_fail("mt5_risk", reason)
        lot_send = float(lot_result.lot_size)
        actual_risk_per_leg = lot_result.actual_risk
        if actual_risk_per_leg is None:
            actual_risk_per_leg = estimate_actual_risk(lot_signal, lot_send)
        actual_risk_per_leg = float(actual_risk_per_leg or 0.0)
        actx = _analytics_context_for_trade(
            {
                **signal,
                "lot_risk_usd": actual_risk_per_leg,
            }
        )
        if lot_result.method == "risk_based":
            print(
                f"   risk: target ${target_risk_per_leg:.2f}/trade | "
                f"actual ${actual_risk_per_leg:.2f}/trade | lot {lot_send}"
            )
        else:
            print(f"   fixed lot: {lot_send} | estimated risk ${actual_risk_per_leg:.2f}/trade")

        for i, (leg_price, leg_tp) in enumerate(multi_legs):
            er = shared_er
            label = f"Leg{i + 1}/{len(multi_legs)}"
            print(f"   {label}: {er.order_type.value} @ {er.entry_price} TP={leg_tp}")
            mkt, tix, lid, sent_px, send_ok = _send_single_order(
                symbol,
                lot_send,
                sl,
                leg_tp,
                action,
                er.order_type.value,
                er.entry_price,
                current_price,
                filling_mode,
                er.price_status,
                label,
                notify,
                trade_magic,
                actx,
            )
            any_order_placed_ok = any_order_placed_ok or send_ok
            recorded_mt5_tickets.extend(tix)
            if lid:
                recorded_log_ids.append(lid)
                entry_hints[lid] = sent_px
            if mkt:
                market_for_monitor = True
    else:
        entry_price = execution_price if execution_price else (entry_max or signal.get("entry"))
        lot_signal = {
            **signal,
            "execution_price": entry_price,
        }
        lot_result = resolve_trade_lot(
            lot_signal,
            channel_name=channel_name,
            risk_usd=target_risk_per_leg,
        )
        if not lot_result.can_place or lot_result.lot_size <= 0:
            reason = lot_result.reject_reason or "No valid lot size"
            msg = f"{source or 'trade'} lot sizing rejected: {reason}"
            print(f"❌ {msg}")
            if notify:
                notify(f"❌ {msg}")
            return _place_fail("mt5_risk", reason)
        lot_send = float(lot_result.lot_size)
        actual_risk_per_leg = lot_result.actual_risk
        if actual_risk_per_leg is None:
            actual_risk_per_leg = estimate_actual_risk(lot_signal, lot_send)
        actual_risk_per_leg = float(actual_risk_per_leg or 0.0)
        actx = _analytics_context_for_trade(
            {
                **signal,
                "lot_risk_usd": actual_risk_per_leg,
            }
        )
        if lot_result.method == "risk_based":
            print(
                f"   {order_type_str} @ {entry_price} | {price_status} | "
                f"risk target ${target_risk_per_leg:.2f}/trade | "
                f"actual ${actual_risk_per_leg:.2f}/trade | TP {tps}"
            )
        else:
            print(
                f"   {order_type_str} @ {entry_price} | {price_status} | "
                f"fixed lot {lot_send} | estimated risk ${actual_risk_per_leg:.2f}/trade | TP {tps}"
            )

        for i, tp in enumerate(tps):
            mkt, tix, lid, sent_px, send_ok = _send_single_order(
                symbol,
                lot_send,
                sl,
                tp,
                action,
                order_type_str,
                entry_price,
                current_price,
                filling_mode,
                price_status,
                f"TP{i + 1}",
                notify,
                trade_magic,
                actx,
            )
            any_order_placed_ok = any_order_placed_ok or send_ok
            recorded_mt5_tickets.extend(tix)
            if lid:
                recorded_log_ids.append(lid)
                entry_hints[lid] = sent_px
            if mkt:
                market_for_monitor = True

    print("   " + "─" * 48)

    # Map to open position tickets now (market fills); pendings may appear later under same magic
    time.sleep(0.15)
    pos_now = _mt5_positions_get(symbol=symbol, context="post-place snapshot") or []
    for p in pos_now:
        if _position_magic(p) == int(trade_magic) and p.ticket not in recorded_mt5_tickets:
            recorded_mt5_tickets.append(int(p.ticket))

    if recorded_log_ids and TRADE_ANALYTICS_ENABLED:
        for lid in recorded_log_ids:
            try:
                refresh_row_from_mt5(
                    lid,
                    symbol,
                    trade_magic,
                    entry_target_hint=entry_hints.get(lid),
                )
            except Exception as exc:
                print(f"⚠️ Trade analytics post-place refresh ({lid}): {exc}")
        try:
            start_trade_sync_watchdog(
                recorded_log_ids, symbol, trade_magic, hints=entry_hints
            )
        except Exception as exc:
            print(f"⚠️ Trade analytics watchdog start: {exc}")

    if (
        _is_eliz_signal(signal)
        and any_order_placed_ok
        and not market_for_monitor
        and not signal.get("eliz_explicit_limit")
    ):
        _cancel_eliz_pending_if_tp1_already_reached(
            signal,
            symbol,
            action,
            trade_magic,
            tick,
            notify,
            context="signal placement",
        )
    elif _is_eliz_signal(signal) and signal.get("eliz_explicit_limit"):
        print("[Eliz] BUY/SELL LIMIT signal — skip TP1 pre-cancel; keep pending limit order")

    monitor_tp = _resolve_tp1_monitor_level(signal, multi_legs=multi_legs, tps=tps)
    if (
        signal.get("eliz_awaiting_levels")
        and monitor_tp is not None
        and not signal.get("eliz_explicit_limit")
    ):
        print(
            f"[Eliz] alert — TP1 monitor on temp TP {monitor_tp} "
            "(full format may not arrive)"
        )

    # Any non-immediate fill: wait until a position exists, then watch TP1 (covers Pat limit, multi-leg pendings).
    wait_pos = not market_for_monitor
    if monitor_tp is not None and float(monitor_tp or 0) <= 0:
        monitor_tp = None
    if monitor_tp is not None and any_order_placed_ok:
        _start_tp1_monitor_thread(
            symbol,
            monitor_tp,
            action,
            notify,
            trade_magic,
            list(recorded_mt5_tickets),
            wait_for_first_position=wait_pos,
            analytics_log_ids=list(recorded_log_ids),
            source="live",
            skip_tp1_precancel=bool(signal.get("eliz_explicit_limit")),
        )
    elif monitor_tp is not None and not any_order_placed_ok:
        print("⏭️ Skipping TP1 monitor: no order was accepted by MT5 (e.g. market closed).")
        if notify:
            notify(
                "⏭️ TP1 monitor skipped — no working order or position was created "
                "(check MT5 / session hours)."
            )
    elif notify and order_type_str != "MARKET":
        notify("⏰ No TP1 to monitor for this signal.")

    if any_order_placed_ok:
        return PlaceTradeResult(
            ok=True,
            reason="executed",
            detail=f"MT5 accepted order(s) for {symbol} {action}",
            tickets=tuple(recorded_mt5_tickets),
        )
    return _place_fail(
        "mt5_rejected",
        "No order was accepted by MT5 (check session hours, margin, or stop levels)",
    )


def monitor_tp1(
    symbol,
    tp1,
    action,
    notify,
    trade_magic: int,
    recorded_mt5_tickets: List[int],
    wait_for_first_position: bool = False,
    analytics_log_ids: Optional[List[str]] = None,
    skip_tp1_precancel: bool = False,
    **kwargs,
):
    """
    When TP1 is touched: BE on open positions for this magic, then cancel unfilled pendings.

    If wait_for_first_position (e.g. all legs started as limits), block until at least one
    position with this magic exists, then watch price for TP1.
    """
    print()
    print("[TP1] " + "─" * 48)
    print(f"[TP1] {symbol} | TP1={tp1} | {action} | magic={trade_magic}")
    print("[TP1] " + "─" * 48)

    _wait_for_mt5_connection("TP1 monitor", notify)

    if wait_for_first_position:
        print("[TP1] waiting for first fill…")
        while True:
            pos = _mt5_positions_get(symbol=symbol, context="TP1 wait fill")
            if pos is None:
                pos = _mt5_positions_get(context="TP1 wait fill fallback")
            if pos is None:
                err = _mt5_last_error()
                print(f"[TP1] ⚠️ positions_get failed: {err}")
                time.sleep(2)
                continue
            if any(_position_magic(p) == int(trade_magic) for p in pos):
                break
            pend = _mt5_orders_get(symbol=symbol, context="TP1 wait fill")
            if pend is None:
                pend = _mt5_orders_get(context="TP1 wait fill fallback")
            if pend is None:
                err = _mt5_last_error()
                print(f"[TP1] ⚠️ orders_get failed: {err}")
                time.sleep(2)
                continue
            if not any(
                int(getattr(o, "magic", 0) or 0) == int(trade_magic) for o in pend
            ):
                print("[TP1] stop: no fill and no pendings left (cancelled or filled elsewhere)")
                from src.signal_magic import is_eliz_magic

                if is_eliz_magic(trade_magic):
                    from src.parsers.eliz_pending import pop_pending_by_magic_any_chat

                    pop_pending_by_magic_any_chat(trade_magic)
                if notify:
                    notify(
                        "⏭️ TP1 monitor stopped: pending order(s) removed before fill "
                        "(manual cancel or broker-side removal)."
                    )
                return
            tick = _mt5_symbol_info_tick(symbol, context="TP1 wait fill")
            if tick is None:
                if _mt5_symbol_info(symbol) is None:
                    print(f"[TP1] stop: symbol {symbol} not found on broker")
                    return
                print(f"[TP1] ⚠️ no tick for {symbol} while waiting for fill, retry…")
                time.sleep(2)
                continue
            cancel_tp = kwargs.get("cancel_pending_tp")
            check_tp = float(cancel_tp) if cancel_tp is not None else float(tp1)
            if not skip_tp1_precancel and _tp1_price_touching(
                symbol, action, tick, check_tp
            ):
                print("[TP1] TP1 reached before first fill — cancelling pending orders")
                removed = cancel_pending_orders_for_signal(symbol, trade_magic, notify)
                if notify:
                    if removed:
                        notify(
                            "🎯 TP1 was reached before the entry filled. "
                            "Cancelled pending order(s) for this signal."
                        )
                    else:
                        notify(
                            "🎯 TP1 was reached before the entry filled. "
                            "Pending order cancellation was attempted."
                        )
                return
            time.sleep(2)

    # Baseline open exposure for this signal (TP1 can be missed on a 2s poll if price spikes
    # through TP1 then pulls back — we also treat a drop in position count/volume as TP1 leg done.)
    n0, v0 = 0, 0.0
    for _ in range(120):
        pos = _mt5_positions_get(symbol=symbol, context="TP1 baseline")
        if pos is None:
            pos = _mt5_positions_get(context="TP1 baseline fallback")
        if pos is None:
            err = _mt5_last_error()
            print(f"[TP1] ⚠️ positions_get baseline: {err}")
            time.sleep(1)
            continue
        ml = [p for p in pos if _position_magic(p) == int(trade_magic)]
        if ml:
            n0, v0 = len(ml), sum(float(p.volume) for p in ml)
            print(f"[TP1] watching TP1={tp1} | {n0} pos vol {v0:.4f}")
            break
        time.sleep(1)
    else:
        print(f"[TP1] stop: no position with magic {trade_magic} after 120s")
        return

    n_peak, v_peak = n0, v0
    gone_ticks = 0            # consecutive checks with zero positions
    _GONE_THRESHOLD = 5       # exit after 5 consecutive zero-position polls (~5s)
    no_tick_consecutive = 0
    while True:
        tick = _mt5_symbol_info_tick(symbol, context="TP1 loop")
        if tick is None:
            no_tick_consecutive += 1
            if no_tick_consecutive == 1 or no_tick_consecutive % 10 == 0:
                print(f"[TP1] ⚠️ no tick for {symbol} (retry #{no_tick_consecutive})…")
            pos = _mt5_positions_get(symbol=symbol, context="TP1 loop")
            if pos is None:
                pos = _mt5_positions_get(context="TP1 loop fallback")
            ml = [p for p in (pos or []) if _position_magic(p) == int(trade_magic)]
            if not ml:
                gone_ticks += 1
                if gone_ticks >= _GONE_THRESHOLD:
                    print(
                        f"[TP1] all positions closed for magic {trade_magic} — stop"
                    )
                    if notify:
                        notify(
                            "📉 All positions for this signal are closed (SL hit or manual). "
                            "TP1 monitor stopped."
                        )
                    cancel_pending_orders_for_signal(symbol, trade_magic, notify)
                    return
            else:
                gone_ticks = 0

            if no_tick_consecutive >= 15:
                info = _mt5_symbol_info(symbol)
                if info is None and not ml:
                    print(
                        f"[TP1] symbol {symbol} not found on broker and no open positions for magic {trade_magic} — stop"
                    )
                    return

            time.sleep(1)
            continue

        no_tick_consecutive = 0

        fired = False
        if _tp1_price_touching(symbol, action, tick, float(tp1)):
            fired = True
        else:
            pos = _mt5_positions_get(symbol=symbol, context="TP1 loop")
            if pos is None:
                pos = _mt5_positions_get(context="TP1 loop fallback")
            if pos is not None:
                ml = [p for p in pos if _position_magic(p) == int(trade_magic)]
                n = len(ml)
                v = sum(float(p.volume) for p in ml) if ml else 0.0
                if n > n_peak:
                    n_peak = n
                if v > v_peak + 1e-9:
                    v_peak = v
                if n == 0:
                    gone_ticks += 1
                    if gone_ticks >= _GONE_THRESHOLD:
                        print(
                            f"[TP1] all positions closed (SL or manual) for magic {trade_magic} — stop"
                        )
                        if notify:
                            notify(
                                "📉 All positions for this signal are closed (SL hit or manual). "
                                "TP1 monitor stopped."
                            )
                        cancel_pending_orders_for_signal(symbol, trade_magic, notify)
                        return
                else:
                    gone_ticks = 0
                if n_peak > 0 and n > 0 and (n < n_peak or v < v_peak - 1e-6):
                    fired = True
                    print(
                        f"[TP1] exposure drop pos {n_peak}→{n} vol {v_peak:.4f}→{v:.4f} → manage"
                    )

        if fired:
            if notify:
                notify(
                    "🎯 TP1 price touched or first leg closed → BE on open positions; "
                    "cancel sibling pendings"
                )
            _on_tp1_hit_manage_siblings(
                symbol,
                trade_magic,
                recorded_mt5_tickets,
                notify,
                analytics_log_ids=analytics_log_ids,
            )
            break

        time.sleep(1)


def _on_tp1_hit_manage_siblings(
    symbol: str,
    trade_magic: int,
    recorded_mt5_tickets: List[int],
    notify,
    analytics_log_ids: Optional[List[str]] = None,
) -> None:
    """
    After TP1: move SL to breakeven on open positions for this signal, then remove
    any unfilled pending orders with the same magic (orphan legs from the same post).
    """
    move_sl_to_breakeven_for_signal(symbol, trade_magic, recorded_mt5_tickets, notify)
    removed = cancel_pending_orders_for_signal(symbol, trade_magic, notify)
    if analytics_log_ids and TRADE_ANALYTICS_ENABLED:
        try:
            mark_tp1_post_management(list(analytics_log_ids), symbol, trade_magic)
        except Exception as exc:
            print(f"⚠️ Trade analytics TP1 Excel update: {exc}")


def cancel_pending_orders_for_signal(symbol: str, trade_magic: int, notify) -> int:
    """
    Delete pending (limit/stop) orders on symbol that match trade_magic.
    """
    if not _ensure_mt5_connection("cancel pending orders", notify):
        return 0

    orders = _mt5_orders_get(symbol=symbol, context="cancel pending orders", notify=notify)
    if orders is None:
        err = _mt5_last_error()
        print(f"⚠️ cancel pendings: orders_get failed: {err}")
        return 0

    trade_magic = int(trade_magic)
    removed = 0
    for order in orders:
        if int(getattr(order, "magic", 0) or 0) != trade_magic:
            continue
        req = {
            "action": mt5.TRADE_ACTION_REMOVE,
            "order": order.ticket,
            "symbol": symbol,
        }
        res, _last_err, _attempts = _order_send_with_retry(req)
        ok = res is not None and res.retcode == _TRADE_DONE
        rc = getattr(res, "retcode", "?") if res is not None else "?"
        print(f"   remove #{order.ticket}: {'ok' if ok else f'fail rc={rc}'}")
        if ok:
            removed += 1

    if removed > 0:
        from src.signal_magic import is_eliz_magic

        if is_eliz_magic(trade_magic):
            from src.parsers.eliz_pending import pop_pending_by_magic_any_chat

            pop_pending_by_magic_any_chat(trade_magic)

    if notify and removed:
        notify(
            f"🗑️ Cancelled {removed} unfilled pending order(s) for this signal "
            f"(magic {trade_magic})"
        )
    return removed


def _breakeven_price(pos, symbol: str) -> float:
    """
    Breakeven SL = position open price + a small spread buffer so the broker does not
    reject the SL as too close to the current price and so we lock in at least commission cost.

    BUY positions: SL must be below bid.  We add +1 point to open_price (locks in tiny profit).
    SELL positions: SL must be above ask. We subtract 1 point from open_price.
    If the adjustment would violate the stop-level constraint we fall back to raw open_price.
    """
    info = _mt5_symbol_info(symbol, context="breakeven price")
    pt = float(getattr(info, "point", 0) or 0) if info is not None else 0.0
    if pt <= 0:
        pt = 0.01
    digits = int(getattr(info, "digits", 0) or 5) if info is not None else 2
    base = float(pos.price_open)
    pos_type = int(getattr(pos, "type", -1))
    # 0 = BUY, 1 = SELL
    if pos_type == 0:
        be = round(base + pt, digits)
    elif pos_type == 1:
        be = round(base - pt, digits)
    else:
        be = round(base, digits)
    return be


def _position_is_at_or_better_than_be(pos, symbol: str, be: Optional[float] = None) -> bool:
    if be is None:
        be = _breakeven_price(pos, symbol)
    cur_sl = float(getattr(pos, "sl", 0) or 0)
    pos_type = int(getattr(pos, "type", -1))
    if pos_type == 0:
        return cur_sl >= be - 0.001
    if pos_type == 1:
        return 0 < cur_sl <= be + 0.001
    return False


def move_sl_to_breakeven_for_signal(
    symbol: str, trade_magic: int, recorded_mt5_tickets: List[int], notify
) -> None:
    """
    Set SL to breakeven (open price + 1 point buffer) only for positions that belong
    to this execution. Prefer position ticket in recorded_mt5_tickets (from order_send +
    snapshot); if none match (e.g. pending filled with new ticket), fall back to magic.
    """
    if not _ensure_mt5_connection("breakeven", notify):
        return

    ticket_set = {int(t) for t in recorded_mt5_tickets if t}
    positions = _mt5_positions_get(symbol=symbol, context="breakeven", notify=notify) or []

    by_magic = [p for p in positions if _position_magic(p) == int(trade_magic)]
    to_update = by_magic

    if not to_update:
        msg = (
            f"⚠️ Breakeven: no open position on {symbol} with magic {trade_magic} "
            f"(already flat at TP1/SL, or magic mismatch vs MT5)."
        )
        print(msg)
        if notify:
            notify(msg)
        return

    updated = 0
    failed = 0
    for pos in to_update:
        be = _breakeven_price(pos, symbol)
        cur_sl = float(getattr(pos, "sl", 0) or 0)
        pos_type = int(getattr(pos, "type", -1))
        already_at_be = _position_is_at_or_better_than_be(pos, symbol, be)
        # Skip if SL is already at or better than breakeven
        if already_at_be and pos_type == 0:
            print(f"   BE SL position {pos.ticket}: SL {cur_sl} already ≥ BE {be}, skip")
            continue
        if already_at_be and pos_type == 1:
            print(f"   BE SL position {pos.ticket}: SL {cur_sl} already ≤ BE {be}, skip")
            continue
        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "symbol": pos.symbol,
            "position": pos.ticket,
            "sl": be,
            "tp": pos.tp,
        }
        res, _last_err, _attempts = _order_send_with_retry(request)
        ok = res is not None and int(getattr(res, "retcode", -1)) == int(_TRADE_DONE)
        rc = getattr(res, "retcode", None) if res is not None else None
        cmt = getattr(res, "comment", "") if res is not None else ""
        if ok:
            updated += 1
        else:
            failed += 1
        print(
            f"   BE SL position {pos.ticket} {pos.symbol} (magic {trade_magic}) → SL {be} "
            f"{'ok' if ok else 'FAILED'} retcode={rc} comment={cmt!r}"
        )
        if not ok and rc == 10016:
            # Invalid stops — retry with raw open price (no buffer)
            raw_be = float(pos.price_open)
            request["sl"] = raw_be
            res2, _last_err2, _attempts2 = _order_send_with_retry(request)
            ok2 = res2 is not None and int(getattr(res2, "retcode", -1)) == int(_TRADE_DONE)
            rc2 = getattr(res2, "retcode", None) if res2 is not None else None
            print(
                f"   BE SL retry (raw open) position {pos.ticket} → SL {raw_be} "
                f"{'ok' if ok2 else 'FAILED'} retcode={rc2}"
            )
            if ok2:
                updated += 1
                failed -= 1

    if notify and updated:
        notify(
            f"🔁 SL → BE for {updated} position(s) "
            f"(tickets {sorted(ticket_set) or 'magic fallback'})"
        )
    if notify and failed:
        notify(f"⚠️ BE SL failed for {failed} position(s) — check MT5 logs")


def move_sl_to_breakeven_for_magic(symbol: str, trade_magic: int, notify) -> None:
    """Backward-compatible: BE all positions on symbol with this magic."""
    move_sl_to_breakeven_for_signal(symbol, trade_magic, [], notify)


def _eliz_item_side(item, kind: str) -> Optional[str]:
    if kind == "position":
        pos_type = int(getattr(item, "type", -1))
        if pos_type == int(getattr(mt5, "POSITION_TYPE_BUY", 0)):
            return "BUY"
        if pos_type == int(getattr(mt5, "POSITION_TYPE_SELL", 1)):
            return "SELL"
        return None
    order_type = int(getattr(item, "type", -1))
    buy_types = {
        int(getattr(mt5, "ORDER_TYPE_BUY", 0)),
        int(getattr(mt5, "ORDER_TYPE_BUY_LIMIT", 2)),
        int(getattr(mt5, "ORDER_TYPE_BUY_STOP", 4)),
    }
    sell_types = {
        int(getattr(mt5, "ORDER_TYPE_SELL", 1)),
        int(getattr(mt5, "ORDER_TYPE_SELL_LIMIT", 3)),
        int(getattr(mt5, "ORDER_TYPE_SELL_STOP", 5)),
    }
    if order_type in buy_types:
        return "BUY"
    if order_type in sell_types:
        return "SELL"
    return None


def _eliz_item_entry_price(item, kind: str) -> Optional[float]:
    if kind == "position":
        try:
            return round(float(getattr(item, "price_open", 0) or 0), 5)
        except (TypeError, ValueError):
            return None
    try:
        return round(float(getattr(item, "price_open", 0) or 0), 5)
    except (TypeError, ValueError):
        return None


def find_eliz_trade_magic_in_entry_range(
    symbol: str,
    action: str,
    low: float,
    high: float,
    notify=None,
) -> Optional[int]:
    """
    Return trade magic for an open Eliz position/pending whose entry price is
    inside [low, high]. Only Eliz-source trades are considered.
    """
    from src.signal_magic import is_eliz_magic

    if not _ensure_mt5_connection("eliz range match", notify):
        return None

    sym = str(symbol or "").strip()
    if not sym or not _mt5_symbol_select(sym, True, context="eliz range match", notify=notify):
        return None

    side = str(action or "").strip().upper()
    lo = round(float(low), 5)
    hi = round(float(high), 5)
    matches: list[tuple[int, int]] = []

    positions = _mt5_positions_get(symbol=sym, context="eliz range match", notify=notify) or []
    for pos in positions:
        magic = int(_position_magic(pos))
        if not is_eliz_magic(magic):
            continue
        item_side = _eliz_item_side(pos, "position")
        if item_side and item_side != side:
            continue
        entry_px = _eliz_item_entry_price(pos, "position")
        if entry_px is None or not (lo - 1e-4 <= entry_px <= hi + 1e-4):
            continue
        matches.append((int(getattr(pos, "time", 0) or 0), magic))

    orders = _mt5_orders_get(symbol=sym, context="eliz range match", notify=notify) or []
    for order in orders:
        magic = int(getattr(order, "magic", 0) or 0)
        if not is_eliz_magic(magic):
            continue
        item_side = _eliz_item_side(order, "order")
        if item_side and item_side != side:
            continue
        entry_px = _eliz_item_entry_price(order, "order")
        if entry_px is None or not (lo - 1e-4 <= entry_px <= hi + 1e-4):
            continue
        matches.append((int(getattr(order, "time_setup", 0) or 0), magic))

    if not matches:
        return None
    matches.sort()
    return int(matches[-1][1])


def apply_eliz_sl_tp(
    trade_magic: int,
    *,
    symbol: str,
    action: str,
    sl: float,
    tp: float | list[float],
    tps: Optional[list[float]] = None,
    notify=None,
) -> dict:
    """
    Apply SL and TPs (up to 2 TPs for dual legs) from a full Eliz message to an existing alert trade
    (open positions and pending orders with the same trade magic).
    """
    from src.signal_magic import is_eliz_magic

    result = {"updated": 0, "failed": 0, "skipped": 0, "details": []}
    if not _ensure_mt5_connection("eliz SL/TP update", notify):
        return result

    sym = str(symbol or "").strip()
    if not sym or not _mt5_symbol_select(sym, True, context="eliz SL/TP update", notify=notify):
        msg = f"Symbol {sym or '?'} not available in MT5"
        print(f"❌ Eliz SL/TP: {msg}")
        if notify:
            notify(f"❌ Eliz SL/TP: {msg}")
        return result

    side = str(action or "").strip().upper()
    if tps is not None:
        raw_tps = list(tps)
    elif isinstance(tp, (list, tuple)):
        raw_tps = list(tp)
    else:
        raw_tps = [tp]

    sl_norm = _round_sl_tp(sym, float(sl), float(raw_tps[0]))[0]
    tps_norm = [_round_sl_tp(sym, float(sl), float(t))[1] for t in raw_tps]
    tp1_norm = tps_norm[0]
    magic = int(trade_magic)

    print()
    print("▶ Eliz SL/TP update " + "─" * (_LOG_W - 18))
    print(f"   {sym} {side} | magic {magic} | SL {sl_norm} | TPs {tps_norm}")

    positions = _mt5_positions_get(symbol=sym, context="eliz SL/TP update", notify=notify) or []
    orders = _mt5_orders_get(symbol=sym, context="eliz SL/TP update", notify=notify) or []
    items = [
        ("position", p)
        for p in positions
        if is_eliz_magic(_position_magic(p)) and int(_position_magic(p)) == magic
    ] + [
        ("order", o)
        for o in orders
        if is_eliz_magic(int(getattr(o, "magic", 0) or 0))
        and int(getattr(o, "magic", 0) or 0) == magic
    ]

    if not items:
        msg = f"No open Eliz position/order on {sym} for magic {magic}"
        print(f"⚠️ {msg}")
        if notify:
            notify(f"⚠️ {msg}")
        result["target_missing"] = True
        return result

    from src.parsers.eliz_fx_academy import check_eliz_entry_sl_distance

    for kind, item in items:
        entry_px = _eliz_item_entry_price(item, kind)
        if entry_px is not None:
            dist_err = check_eliz_entry_sl_distance(entry_px, sl_norm)
            if dist_err:
                print(f"❌ Eliz SL/TP: {dist_err} (entry {entry_px})")
                if notify:
                    notify(f"❌ Eliz SL/TP: {dist_err}")
                return result

    # Sort items by ticket so Leg 1 (earlier ticket) gets TP1 and Leg 2 (later ticket) gets TP2
    items = sorted(items, key=lambda x: int(getattr(x[1], "ticket", 0) or 0))

    # If only 1 item remains and multiple TPs were provided, check if remaining item is Leg 2
    from src.parsers.eliz_fx_academy import temp_sl_tp_for_alert
    assigned_tps = []
    if len(items) == 1 and len(tps_norm) > 1:
        single_kind, single_item = items[0]
        cur_tp = float(getattr(single_item, "tp", 0) or 0)
        entry_px = _eliz_item_entry_price(single_item, single_kind)
        if entry_px is not None:
            _, alert_tps = temp_sl_tp_for_alert(side, entry_px)
            if len(alert_tps) > 1 and abs(cur_tp - alert_tps[1]) < abs(cur_tp - alert_tps[0]):
                assigned_tps = [tps_norm[1]]
            else:
                assigned_tps = [tps_norm[0]]
        else:
            assigned_tps = [tps_norm[0]]
    else:
        for idx in range(len(items)):
            assigned_tps.append(tps_norm[min(idx, len(tps_norm) - 1)])

    for (kind, item), target_tp in zip(items, assigned_tps):
        item_side = _eliz_item_side(item, kind)
        if item_side and item_side != side:
            result["skipped"] += 1
            continue

        if kind == "position":
            request = {
                "action": mt5.TRADE_ACTION_SLTP,
                "symbol": sym,
                "position": int(item.ticket),
                "sl": sl_norm,
                "tp": target_tp,
            }
            label = f"position {item.ticket}"
        else:
            request = {
                "action": mt5.TRADE_ACTION_MODIFY,
                "order": int(item.ticket),
                "price": float(getattr(item, "price_open", 0) or 0),
                "sl": sl_norm,
                "tp": target_tp,
            }
            label = f"order {item.ticket}"

        res, last_err, _attempts = _order_send_with_retry(request)
        ok = res is not None and int(getattr(res, "retcode", -1)) == int(_TRADE_DONE)
        if ok:
            result["updated"] += 1
            print(f"   ok {label}: SL/TP → {sl_norm} / {target_tp}")
        else:
            result["failed"] += 1
            rc = getattr(res, "retcode", None) if res is not None else None
            print(f"   fail {label}: retcode={rc} {last_err}")

    summary = (
        f"Eliz SL/TP: {result['updated']} updated, "
        f"{result['skipped']} skipped, {result['failed']} failed"
    )
    print(summary)
    if notify:
        tp_label = f"TPs {tps_norm}" if len(tps_norm) > 1 else f"TP {tp1_norm}"
        notify(f"📎 {summary}\nSL {sl_norm} | {tp_label}")
    tick = _mt5_symbol_info_tick(sym, context="Eliz SL/TP TP1 check", notify=notify)
    _cancel_eliz_pending_if_tp1_already_reached(
        {"source": "ELIZFXACADEMY", "tp": [tp1_norm], "order_type": "LIMIT"},
        sym,
        side,
        magic,
        tick,
        notify,
        context="full-format SL/TP update",
    )
    positions_after = _mt5_positions_get(symbol=sym, context="eliz SL/TP post-update") or []
    has_position = any(_position_magic(p) == magic for p in positions_after)
    has_pending = _has_pending_for_magic(sym, magic)
    if has_pending or has_position:
        _start_tp1_monitor_thread(
            sym,
            tp1_norm,
            side,
            notify,
            magic,
            [],
            wait_for_first_position=has_pending and not has_position,
            analytics_log_ids=None,
            source="eliz-sl-tp-update",
        )
    return result


