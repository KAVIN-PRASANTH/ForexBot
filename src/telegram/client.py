"""
Telegram client for receiving and processing trading signals
Handles connection, message reception, signal parsing, validation, and execution
"""
import sys
import asyncio
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

_IST = timezone(timedelta(hours=5, minutes=30))

from telethon import TelegramClient, events

from src.config import API_ID, API_HASH, CHANNELS
from src.config.settings import (
    ELIZFXACADEMY_TELEGRAM_PEER_ID,
    ELIZ_TEST_TELEGRAM_USERNAME,
    FIXED_RISK_USD,
    SIGNAL_NOTEBOOK_ENABLED,
    SIGNAL_NOTEBOOK_REL_PATH,
    TRADE_ANALYTICS_ENABLED,
)
from src.signal_notebook import append_signal_record
from src.analytics import append_trade_row, new_log_id
from src.mt5_symbols import resolve_broker_symbol
from src.parsers import get_parser_for_channel
from src.parsers.eliz_fx_academy import (
    ELIZ_ALERT_FIXED_LOT,
    check_eliz_entry_sl_distance,
    classify_eliz_message,
    eliz_reference_entry,
    first_tp_only,
    validate_eliz_signal,
)
from src.parsers.eliz_fx_academy import full_entry_range
from src.parsers.eliz_pending import (
    find_eliz_full_update_target,
    find_overlapping_pending_alert,
    pop_pending,
    pop_pending_by_magic,
    pop_pending_by_magic_any_chat,
    register_pending,
)
from src.parsers.plausibility import is_plausible_trade_post
from src.risk_management import (
    validate_signal,
    validate_entry_zone,
    estimate_actual_risk,
    resolve_trade_lot,
)
from src.meta import (
    apply_eliz_sl_tp,
    cancel_unfilled_pendings_for_new_signal,
    find_eliz_trade_magic_in_entry_range,
    place_trade,
)
from src.signal_magic import trade_group_magic
from src.signal_display import format_entry_zone_text

_SESSION_NAME = "session"
_RECONNECT_DELAY_SEC = 5.0
_RECENT_SIGNAL_TTL_SEC = 6 * 60 * 60
_STATUS_PATH = Path(__file__).resolve().parents[2] / "cache" / "telegram_status.json"
_HEARTBEAT_INTERVAL_SEC = 30.0


def _build_client() -> TelegramClient:
    return TelegramClient(
        _SESSION_NAME,
        API_ID,
        API_HASH,
        auto_reconnect=True,
        connection_retries=5,
        retry_delay=5,
        request_retries=5,
    )


def _publish_client(cli: TelegramClient) -> TelegramClient:
    global client
    client = cli
    pkg = sys.modules.get("src.telegram")
    if pkg is not None:
        setattr(pkg, "client", cli)
    return cli


client = _publish_client(_build_client())

main_loop = None

_MAX_DEDUP_ENTRIES = 500
_TRADE_EXECUTOR_MAX_WORKERS = 8
_TRADE_EXECUTOR = ThreadPoolExecutor(
    max_workers=_TRADE_EXECUTOR_MAX_WORKERS,
    thread_name_prefix="trade-exec",
)

class _BoundedDedup:
    """Bounded set that evicts oldest entries when full."""

    def __init__(self, maxlen: int = _MAX_DEDUP_ENTRIES):
        self._store: OrderedDict = OrderedDict()
        self._maxlen = maxlen

    def __contains__(self, item):
        return item in self._store

    def add(self, item):
        if item in self._store:
            self._store.move_to_end(item)
            return
        self._store[item] = None
        if len(self._store) > self._maxlen:
            self._store.popitem(last=False)


class _TimedDedup:
    """Bounded set with TTL eviction for recent duplicate signals."""

    def __init__(self, maxlen: int = _MAX_DEDUP_ENTRIES, ttl_sec: float = _RECENT_SIGNAL_TTL_SEC):
        self._store: OrderedDict = OrderedDict()
        self._maxlen = maxlen
        self._ttl_sec = float(ttl_sec)

    def _prune(self, now: float) -> None:
        while self._store:
            first_key = next(iter(self._store))
            if now - float(self._store[first_key]) <= self._ttl_sec:
                break
            self._store.popitem(last=False)
        while len(self._store) > self._maxlen:
            self._store.popitem(last=False)

    def __contains__(self, item) -> bool:
        now = time.monotonic()
        self._prune(now)
        seen_at = self._store.get(item)
        if seen_at is None:
            return False
        if now - float(seen_at) > self._ttl_sec:
            self._store.pop(item, None)
            return False
        self._store.move_to_end(item)
        return True

    def add(self, item) -> None:
        now = time.monotonic()
        self._store[item] = now
        self._store.move_to_end(item)
        self._prune(now)


processed_message_ids = _BoundedDedup()
processed_signal_fingerprints = _TimedDedup()

# Channels without @username use title — note once per chat in logs
_logged_fallback_channel_ids = set()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_telegram_status(
    state: str,
    *,
    cli: Optional[TelegramClient] = None,
    listening: bool = False,
    detail: str = "",
    last_message_channel: str = "",
) -> None:
    """Persist a tiny health snapshot for scripts/telegram_status.py."""
    try:
        connected = bool(cli.is_connected()) if cli is not None else False
    except Exception:
        connected = False

    payload = {
        "state": state,
        "listening": bool(listening),
        "connected": connected,
        "pid": os.getpid(),
        "updated_at_utc": _utc_now_iso(),
        "channels": [str(ch) for ch in CHANNELS],
        "detail": str(detail or ""),
        "last_message_channel": str(last_message_channel or ""),
    }
    try:
        _STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
        _STATUS_PATH.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding="utf-8")
    except Exception as exc:
        print(f"Warning: could not write Telegram status: {exc}")


async def _telegram_health_heartbeat(cli: TelegramClient) -> None:
    """Refresh status file; log only when connection drops or comes back."""
    last_connected: Optional[bool] = None
    while True:
        try:
            connected = bool(cli.is_connected())
        except Exception:
            connected = False

        if last_connected is not None:
            if last_connected and not connected:
                print("[TG] connection lost")
            elif not last_connected and connected:
                print("[TG] reconnected — listening resumed")

        if connected:
            _write_telegram_status("listening", cli=cli, listening=True, detail="heartbeat")
        else:
            _write_telegram_status(
                "disconnected",
                cli=cli,
                listening=False,
                detail="heartbeat (not connected)",
            )

        last_connected = connected
        await asyncio.sleep(_HEARTBEAT_INTERVAL_SEC)


def _channel_tag(event, channel_name: str) -> str:
    """Short label for logs: @username when set, else title/id."""
    if event.chat.username:
        return f"@{event.chat.username}"
    return str(channel_name).replace("\n", " ")[:80] or str(event.chat_id)


def _channel_line_for_log(event, ch: str, channel_name: str, cid: int) -> str:
    """Channel line; first message from a group without @username adds a short hint."""
    if event.chat.username is not None:
        return ch
    if cid not in _logged_fallback_channel_ids:
        _logged_fallback_channel_ids.add(cid)
        return f"{ch} (no @username — parser matches by chat title)"
    return ch


LOG_W = 56


def _message_line_for_log(message: str, max_len: int = 400) -> str:
    one = " ".join(message.split())
    if len(one) > max_len:
        return one[:max_len] + "…"
    return one


def _signal_number(value: object) -> Optional[float]:
    try:
        return round(float(value), 6)
    except (TypeError, ValueError):
        return None


def _signal_fingerprint(signal: dict) -> Optional[tuple]:
    action = str(signal.get("action") or "").strip().upper()
    symbol = str(signal.get("symbol") or "").strip().upper()
    entry_min = _signal_number(signal.get("entry_min"))
    entry_max = _signal_number(signal.get("entry_max"))
    sl = _signal_number(signal.get("sl"))
    tp_values = tuple(
        tp
        for tp in (_signal_number(x) for x in (signal.get("tp") or []))
        if tp is not None
    )
    if not action or not symbol or entry_min is None or entry_max is None or sl is None or not tp_values:
        return None
    return (action, symbol, entry_min, entry_max, sl, tp_values)


def _log_trade_future(fut) -> None:
    """Surface background execution exceptions to the terminal log."""
    try:
        exc = fut.exception()
    except Exception as cb_exc:
        print(f"⚠️ Trade execution future callback failed: {cb_exc}")
        return
    if exc is not None:
        print(f"❌ Trade execution thread failed: {exc}")


def _make_trade_notebook_callback(signal: dict, raw_message: str):
    """After MT5 ``place_trade`` finishes, record executed / failed in the signal notebook."""

    def _cb(fut) -> None:
        _log_trade_future(fut)
        if not SIGNAL_NOTEBOOK_ENABLED:
            return
        channel_name = str(signal.get("channel_name") or "unknown")
        try:
            exc = fut.exception()
        except Exception:
            exc = None
        if exc is not None:
            append_signal_record(
                channel_name=channel_name,
                executed=False,
                reason="mt5_exception",
                detail=str(exc),
                parsed=signal,
                raw_message=raw_message,
                rel_path=_notebook_rel_path(),
            )
            return
        try:
            result = fut.result()
        except Exception as exc:
            append_signal_record(
                channel_name=channel_name,
                executed=False,
                reason="mt5_exception",
                detail=str(exc),
                parsed=signal,
                raw_message=raw_message,
                rel_path=_notebook_rel_path(),
            )
            return
        if result is None:
            append_signal_record(
                channel_name=channel_name,
                executed=False,
                reason="mt5_rejected",
                detail="place_trade returned no result",
                parsed=signal,
                raw_message=raw_message,
                rel_path=_notebook_rel_path(),
            )
            return
        append_signal_record(
            channel_name=channel_name,
            executed=bool(getattr(result, "ok", False)),
            reason=str(getattr(result, "reason", "") or ("executed" if getattr(result, "ok", False) else "mt5_rejected")),
            detail=str(getattr(result, "detail", "") or ""),
            parsed=signal,
            raw_message=raw_message,
            mt5_tickets=getattr(result, "tickets", None),
            rel_path=_notebook_rel_path(),
        )

    return _cb


def _log_section_rule() -> None:
    print("─" * LOG_W)


def _log_section_close() -> None:
    """End of one Telegram message block (noise or finished quick path)."""
    _log_section_rule()
    print()


def _log_pipeline_done() -> None:
    """End of handled signal: Telegram pipeline handed off to MT5 thread."""
    print("═" * LOG_W)
    print()


def _log_message_verdict(
    ch_line: str, message: str, verdict: str, *, end_section: bool = True
) -> None:
    """Console: channel → message → signal yes/no (one block per Telegram post)."""
    print()
    print(f"Channel: {ch_line}")
    print(f"Message: {_message_line_for_log(message)}")
    print(f"Signal: {verdict}")
    if end_section:
        _log_section_close()


def _notebook_rel_path() -> Path:
    return Path(SIGNAL_NOTEBOOK_REL_PATH)


def _record_rejected_signal(
    parsed: dict,
    *,
    channel_name: str,
    trade_magic: int,
    reason: str,
    detail: str = "",
    raw_message: str = "",
) -> None:
    """Persist parsed-but-rejected signals to the local notebook and analytics."""
    if SIGNAL_NOTEBOOK_ENABLED:
        try:
            append_signal_record(
                channel_name=channel_name,
                executed=False,
                reason=reason,
                detail=detail,
                parsed=parsed,
                raw_message=raw_message,
                rel_path=_notebook_rel_path(),
            )
        except Exception as exc:
            print(f"WARNING: signal notebook save failed: {exc}")

    if not TRADE_ANALYTICS_ENABLED:
        return

    ts = datetime.now(_IST).strftime("%Y-%m-%d %H:%M:%S")
    try:
        entry = float(
            parsed.get("execution_price")
            or parsed.get("entry")
            or parsed.get("entry_min")
            or parsed.get("entry_max")
            or 0
        )
    except (TypeError, ValueError):
        entry = 0.0
    row = {
        "log_id": new_log_id(),
        "placed_at_utc": ts,
        "placed_at_ist": ts,
        "symbol": parsed.get("symbol", ""),
        "action": parsed.get("action", ""),
        "channel_name": channel_name,
        "risk_usd": "",
        "reward_usd": 0.0,
        "lot_size": "",
        "win_loss": "REJECTED",
        "closed_at_utc": ts,
        "closed_at_ist": ts,
        "trade_magic": int(trade_magic),
        "position_ticket": "",
        "order_ticket": "",
        "send_ok": False,
        "status": "REJECTED",
        "entry_target_price": entry,
        "last_updated_utc": ts,
        "last_updated_ist": ts,
    }
    try:
        append_trade_row(row)
        print(f"Analytics: rejected signal saved ({reason})")
    except Exception as exc:
        print(f"WARNING: rejected signal analytics save failed: {exc}")


async def send_message(text):
    """Send message to Telegram 'me' chat (saved messages)"""
    await client.send_message("me", text)


def _execute_approved_signal(
    signal: dict,
    notify,
    *,
    chat_id: int,
    is_eliz: bool,
) -> None:
    """Cancel stale pendings for this source, then place the new trade on MT5."""
    source = str(signal.get("source") or "")
    cancelled_magics = cancel_unfilled_pendings_for_new_signal(
        str(signal.get("symbol") or ""),
        str(signal.get("action") or ""),
        source,
        notify,
    )
    if is_eliz and cancelled_magics:
        for magic in cancelled_magics:
            pop_pending_by_magic(chat_id, magic)
    if cancelled_magics:
        label = source or "signal"
        print(
            f"Replaced unfilled pending(s) for {label} — cancelled magic "
            f"{cancelled_magics}"
        )
    place_trade(signal, notify)


def _is_eliz_channel(cid: int, channel_name: str) -> bool:
    if int(cid) == int(ELIZFXACADEMY_TELEGRAM_PEER_ID):
        return True
    title = str(channel_name or "").lower()
    # collectivesignals9626 can now be used for testing other signal formats
    # (e.g., Top Trading Signals), so don't hardcode it as Eliz-only
    # if title == ELIZ_TEST_TELEGRAM_USERNAME.lower():
    #     return True
    return "eliz" in title and "academy" in title


async def _run_trade_pipeline(
    event,
    *,
    ch: str,
    cid: int,
    channel_name: str,
    ch_line: str,
    message: str,
    parsed: dict,
    trade_magic: int,
) -> None:
    """Shared validate → size → execute path after a signal dict is built."""
    is_eliz = (parsed.get("source") or "").upper() == "ELIZFXACADEMY" or bool(
        parsed.get("eliz_phase")
    )
    validation_result = (
        validate_eliz_signal(parsed)
        if is_eliz
        else validate_signal(parsed)
    )
    if not validation_result.is_valid:
        err_lines = "\n".join(f"  • {e}" for e in validation_result.errors)
        print(f"Rejected: validation\n{err_lines}")
        _record_rejected_signal(
            parsed,
            channel_name=channel_name,
            trade_magic=trade_magic,
            reason="validation",
            detail="\n".join(validation_result.errors),
            raw_message=message,
        )
        _log_section_close()
        await send_message(f"❌ [{ch}] SIGNAL VALIDATION FAILED:\n{err_lines}")
        return

    entry_result = validate_entry_zone(parsed)
    if not entry_result.is_valid:
        print(f"Rejected: entry vs price — {entry_result.reason}")
        entry_detail = entry_result.reason or entry_result.message or ""
        _record_rejected_signal(
            parsed,
            channel_name=channel_name,
            trade_magic=trade_magic,
            reason="entry",
            detail=entry_detail,
            raw_message=message,
        )
        _log_section_close()
        await send_message(
            f"❌ [{ch}] ENTRY ZONE VALIDATION FAILED:\n"
            f"{entry_result.message or entry_result.reason}"
        )
        return

    parsed["order_type"] = entry_result.order_type.value
    parsed["execution_price"] = entry_result.entry_price
    parsed["price_status"] = entry_result.price_status

    n_legs = max(len(parsed.get("tp") or []), 1)
    target_risk_per_leg = float(FIXED_RISK_USD)

    if parsed.get("eliz_awaiting_levels"):
        lot_size = round(float(parsed.get("lot_size") or ELIZ_ALERT_FIXED_LOT), 2)
        lot_result_method = str(parsed.get("lot_method") or "eliz_alert_fixed")
        actual_risk = 0.0
    else:
        lot_result = resolve_trade_lot(
            parsed,
            channel_name=channel_name,
            risk_usd=target_risk_per_leg,
        )
        if not lot_result.can_place or lot_result.lot_size <= 0:
            reason = lot_result.reject_reason or "No valid lot size"
            print(f"Rejected: lot sizing — {reason}")
            _record_rejected_signal(
                parsed,
                channel_name=channel_name,
                trade_magic=trade_magic,
                reason="risk",
                detail=reason,
                raw_message=message,
            )
            _log_section_close()
            await send_message(f"❌ [{ch}] RISK CHECK FAILED:\n{reason}")
            return
        lot_size = lot_result.lot_size
        lot_result_method = lot_result.method
        estimated_risk = lot_result.actual_risk
        if estimated_risk is None:
            estimated_risk = estimate_actual_risk(parsed, lot_size)
        actual_risk = float(estimated_risk or 0.0)

    parsed["lot_size"] = lot_size
    parsed["lot_method"] = lot_result_method
    parsed["lot_target_risk_usd"] = target_risk_per_leg
    parsed["lot_risk_usd"] = actual_risk
    parsed["n_legs"] = n_legs

    if not is_eliz:
        signal_key = _signal_fingerprint(parsed)
        if signal_key is not None and signal_key in processed_signal_fingerprints:
            print("Rejected: duplicate signal — recent identical trade already handled")
            _record_rejected_signal(
                parsed,
                channel_name=channel_name,
                trade_magic=trade_magic,
                reason="duplicate",
                detail="Recent identical signal fingerprint already handled",
                raw_message=message,
            )
            _log_section_close()
            return
        if signal_key is not None:
            processed_signal_fingerprints.add(signal_key)

    phase = parsed.get("eliz_phase") or "trade"
    approval_msg = (
        f"✅ TRADE APPROVED ({phase})\n"
        f"Channel: {ch} (chat_id={cid})\n"
        f"{'='*40}\n"
        f"Action: {parsed.get('action')}\n"
        f"Symbol: {parsed.get('symbol')}\n"
        f"Entry Zone: {format_entry_zone_text(parsed)}\n"
        f"Market Price: {entry_result.current_price}\n"
        f"Execution: {entry_result.order_type.value}\n"
        f"Lot Size: {parsed['lot_size']}\n"
        f"SL: {parsed.get('sl')}\n"
        f"TP: {parsed.get('tp')}\n"
    )
    await send_message(approval_msg)

    def notify(msg):
        asyncio.run_coroutine_threadsafe(send_message(msg), main_loop)

    fut = _TRADE_EXECUTOR.submit(
        _execute_approved_signal,
        parsed,
        notify,
        chat_id=int(parsed.get("telegram_chat_id") or cid),
        is_eliz=is_eliz,
    )
    fut.add_done_callback(_make_trade_notebook_callback(parsed, message))
    print("→ MT5 execution task submitted")
    if parsed.get("eliz_awaiting_levels"):
        register_pending(
            chat_id=int(parsed.get("telegram_chat_id") or cid),
            symbol=str(parsed["symbol"]),
            action=str(parsed["action"]),
            entry=float(parsed["entry"]),
            trade_magic=int(trade_magic),
        )
    _log_pipeline_done()


async def _handle_eliz_message(
    event,
    *,
    ch: str,
    cid: int,
    channel_name: str,
    ch_line: str,
    message: str,
) -> None:
    """Eliz FX Academy: alert line first, full format updates SL/TP (first TP only)."""
    message_key = (cid, int(event.message.id))
    if message_key in processed_message_ids:
        _log_message_verdict(ch_line, message, "no — duplicate Telegram message id")
        return
    processed_message_ids.add(message_key)

    classified = classify_eliz_message(message)
    if not classified:
        _log_message_verdict(ch_line, message, "no — not Eliz alert or full format")
        return

    kind = classified.pop("kind")
    _log_message_verdict(ch_line, message, f"yes — Eliz {kind}", end_section=False)
    _log_section_rule()

    if kind == "full":
        full = dict(classified)
        resolved_symbol = resolve_broker_symbol(full.get("symbol"))
        if resolved_symbol:
            full["symbol"] = resolved_symbol

        pending = find_eliz_full_update_target(cid, full)
        if pending:
            tps = list(full.get("tp") or [])
            if not tps:
                print("Rejected: full format has no TP")
                if SIGNAL_NOTEBOOK_ENABLED:
                    append_signal_record(
                        channel_name=channel_name,
                        executed=False,
                        reason="eliz_no_tp",
                        detail="Full Eliz message has no take-profit level",
                        parsed=full,
                        raw_message=message,
                        rel_path=_notebook_rel_path(),
                    )
                _log_section_close()
                return
            tp_list = tps[:2]
            tp1 = float(tp_list[0])
            sl = float(full["sl"])
            ref_entry = eliz_reference_entry(full)
            if ref_entry is not None:
                dist_err = check_eliz_entry_sl_distance(ref_entry, sl)
                if dist_err:
                    print(f"Rejected: {dist_err}")
                    if SIGNAL_NOTEBOOK_ENABLED:
                        append_signal_record(
                            channel_name=channel_name,
                            executed=False,
                            reason="eliz_sl_distance",
                            detail=dist_err,
                            parsed=full,
                            raw_message=message,
                            rel_path=_notebook_rel_path(),
                        )
                    _log_section_close()
                    await send_message(f"❌ [{ch}] ELIZ SL UPDATE REJECTED:\n  • {dist_err}")
                    return

            def notify(msg):
                asyncio.run_coroutine_threadsafe(send_message(msg), main_loop)

            standalone = first_tp_only(full)
            standalone["trade_group_magic"] = trade_group_magic(
                event.chat_id, event.message.id, standalone.get("source") or ""
            )
            standalone["channel_name"] = channel_name
            standalone["telegram_chat_id"] = str(event.chat_id)
            standalone["telegram_message_id"] = event.message.id

            def run_update():
                result = apply_eliz_sl_tp(
                    pending.trade_magic,
                    symbol=full["symbol"],
                    action=full["action"],
                    sl=sl,
                    tp=tp_list,
                    notify=notify,
                )
                if result.get("target_missing"):
                    print(
                        f"Eliz: prior alert magic {pending.trade_magic} no longer on MT5 "
                        f"— placing full format standalone"
                    )
                    pop_pending_by_magic_any_chat(pending.trade_magic)
                    _execute_approved_signal(
                        standalone,
                        notify,
                        chat_id=cid,
                        is_eliz=True,
                    )
                    return result
                if pending.pending is not None:
                    pop_pending(pending.pending)
                return result

            print(
                f"Eliz: full format matches {pending.reason} "
                f"→ update magic {pending.trade_magic} | SL {sl} | TP {tp_list}"
            )
            fut = _TRADE_EXECUTOR.submit(run_update)
            fut.add_done_callback(_log_trade_future)
            print("→ MT5 Eliz SL/TP update submitted")
            _log_pipeline_done()
            return

        parsed = first_tp_only(full)
        trade_magic = trade_group_magic(
            event.chat_id, event.message.id, parsed.get("source") or ""
        )
        parsed["trade_group_magic"] = trade_magic
        parsed["channel_name"] = channel_name
        parsed["telegram_chat_id"] = str(event.chat_id)
        parsed["telegram_message_id"] = event.message.id
        print(
            f"Eliz: full format standalone | {parsed.get('action')} {parsed.get('symbol')} | "
            f"SL {parsed.get('sl')} | TP {parsed.get('tp')} (up to 2 TPs)"
        )
        await _run_trade_pipeline(
            event,
            ch=ch,
            cid=cid,
            channel_name=channel_name,
            ch_line=ch_line,
            message=message,
            parsed=parsed,
            trade_magic=trade_magic,
        )
        return

    # kind == alert
    parsed = dict(classified)
    resolved_symbol = resolve_broker_symbol(parsed.get("symbol"))
    if resolved_symbol:
        parsed["symbol"] = resolved_symbol

    trade_magic = trade_group_magic(
        event.chat_id, event.message.id, parsed.get("source") or ""
    )
    parsed["trade_group_magic"] = trade_magic
    parsed["channel_name"] = channel_name
    parsed["telegram_chat_id"] = str(event.chat_id)
    parsed["telegram_message_id"] = event.message.id

    overlap = find_overlapping_pending_alert(cid, parsed)
    if overlap is not None:
        print(
            f"Eliz: alert skipped — same entry already active "
            f"(magic {overlap.trade_magic}, entry {overlap.entry})"
        )
        _log_section_close()
        return

    print(
        f"Eliz: alert line | {parsed.get('action')} {parsed.get('symbol')} @ {parsed.get('entry')} "
        f"| awaiting SL/TP from full format"
    )

    await _run_trade_pipeline(
        event,
        ch=ch,
        cid=cid,
        channel_name=channel_name,
        ch_line=ch_line,
        message=message,
        parsed=parsed,
        trade_magic=trade_magic,
    )


async def handler(event):
    """
    Main signal handler - receives and processes trading signals from registered channels
    Flow: Receive → Parse → Validate → Check Entry Zone → Calculate Lot → Execute Trade
    
    Entry Zone Logic:
    - BUY:  If price IN [entry_min, entry_max] → MARKET ORDER
            If price < entry_min → LIMIT ORDER at entry_min
            If price > entry_max → LIMIT at entry_max (pullback; no market chase)
    - SELL: If price IN [entry_min, entry_max] → MARKET ORDER
            If price < entry_min → LIMIT at entry_min (wait for price to rise into zone)
            If price > entry_max → PENDING (SELL STOP at entry_max when price pulls back)
    """
    if not event.message.text:
        return

    message = event.message.text.strip()

    # Extract channel information
    channel_name = event.chat.username or event.chat.title or str(event.chat.id)
    ch = _channel_tag(event, channel_name)
    cid = int(event.chat_id)
    ch_line = _channel_line_for_log(event, ch, channel_name, cid)
    _write_telegram_status(
        "listening",
        cli=client,
        listening=True,
        detail="message received",
        last_message_channel=ch,
    )
    print(f"[TG] received message from {ch}")

    if _is_eliz_channel(cid, channel_name):
        await _handle_eliz_message(
            event,
            ch=ch,
            cid=cid,
            channel_name=channel_name,
            ch_line=ch_line,
            message=message,
        )
        return

    parser = get_parser_for_channel(cid) or get_parser_for_channel(channel_name)
    if not parser:
        _log_message_verdict(ch_line, message, "no — no parser for this channel")
        await send_message(f"❌ Unknown channel: {channel_name}")
        return

    # Skip channel chat / recaps that are not shaped like a trade.
    if not is_plausible_trade_post(message):
        _log_message_verdict(ch_line, message, "no — not SL/TP shaped like a trade")
        return

    # Dedup by Telegram message identity, not message text. This still protects
    # against accidental re-delivery of the same Telegram post while allowing a
    # channel to intentionally repost the same signal text later as a new signal.
    message_key = (cid, int(event.message.id))
    if message_key in processed_message_ids:
        _log_message_verdict(ch_line, message, "no — duplicate Telegram message id")
        return

    processed_message_ids.add(message_key)

    _log_message_verdict(ch_line, message, "yes — handling", end_section=False)
    _log_section_rule()

    parsed = parser(message)
    if not parsed:
        print("Rejected: parser returned nothing")
        if SIGNAL_NOTEBOOK_ENABLED:
            append_signal_record(
                channel_name=channel_name,
                executed=False,
                reason="parse_failed",
                detail="Channel parser returned no signal dict",
                raw_message=message,
                rel_path=_notebook_rel_path(),
            )
        _log_section_close()
        await send_message(f"❌ Failed to parse signal from {channel_name}")
        return

    resolved_symbol = resolve_broker_symbol(parsed.get("symbol"))
    if resolved_symbol and resolved_symbol != parsed.get("symbol"):
        print(f"Symbol map: {parsed.get('symbol')} -> {resolved_symbol}")
        parsed["symbol"] = resolved_symbol

    trade_magic = trade_group_magic(event.chat_id, event.message.id, parsed.get("source") or "")
    parsed["trade_group_magic"] = trade_magic
    parsed["channel_name"] = channel_name
    parsed["telegram_chat_id"] = str(event.chat_id)
    parsed["telegram_message_id"] = event.message.id

    print(
        f"Parsed: {parsed.get('action')} {parsed.get('symbol')} | "
        f"SL {parsed.get('sl')} | TP {parsed.get('tp')} | "
        f"entry {format_entry_zone_text(parsed)}"
    )

    await _run_trade_pipeline(
        event,
        ch=ch,
        cid=cid,
        channel_name=channel_name,
        ch_line=ch_line,
        message=message,
        parsed=parsed,
        trade_magic=trade_magic,
    )


def _install_handlers(cli: TelegramClient) -> None:
    cli.add_event_handler(handler, events.NewMessage(chats=CHANNELS))


async def _safe_disconnect(cli: TelegramClient) -> None:
    try:
        await cli.disconnect()
    except Exception:
        pass


def _is_external_task_cancellation() -> bool:
    """
    Distinguish a real outer-task cancellation from an internal/disconnect-related
    CancelledError raised while the bot should keep reconnecting.
    """
    task = asyncio.current_task()
    if task is None:
        return False
    try:
        return bool(task.cancelling())
    except Exception:
        return False


_install_handlers(client)


async def start_bot():
    """Start the Telegram bot and reconnect automatically after disconnects."""
    global main_loop

    main_loop = asyncio.get_running_loop()

    while True:
        active_client = client
        heartbeat_task = None
        try:
            _write_telegram_status("connecting", cli=active_client, detail="starting Telegram client")
            await active_client.start()

            print(f"🚀 Listening to channels: {', '.join(str(c) for c in CHANNELS)}...")
            print("[TG] connected/listening")
            _log_section_rule()
            print()
            _write_telegram_status("listening", cli=active_client, listening=True, detail="connected")
            heartbeat_task = asyncio.create_task(_telegram_health_heartbeat(active_client))

            await active_client.run_until_disconnected()
            _write_telegram_status(
                "disconnected",
                cli=active_client,
                detail=f"restarting in {int(_RECONNECT_DELAY_SEC)} seconds",
            )
            print(
                f"Telegram connection closed; restarting in {int(_RECONNECT_DELAY_SEC)} seconds..."
            )
        except asyncio.CancelledError:
            if _is_external_task_cancellation():
                raise
            print(
                "Telegram client task was cancelled unexpectedly; "
                f"restarting in {int(_RECONNECT_DELAY_SEC)} seconds..."
            )
            _write_telegram_status(
                "cancelled",
                cli=active_client,
                detail=f"unexpected cancellation; restarting in {int(_RECONNECT_DELAY_SEC)} seconds",
            )
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            print(f"Telegram connection lost: {exc}")
            print(
                f"Restarting Telegram client in {int(_RECONNECT_DELAY_SEC)} seconds..."
            )
            _write_telegram_status(
                "error",
                cli=active_client,
                detail=f"{exc}; restarting in {int(_RECONNECT_DELAY_SEC)} seconds",
            )
        finally:
            if heartbeat_task is not None:
                heartbeat_task.cancel()
                try:
                    await heartbeat_task
                except asyncio.CancelledError:
                    pass
            await _safe_disconnect(active_client)

        await asyncio.sleep(_RECONNECT_DELAY_SEC)
        _publish_client(_build_client())
        _install_handlers(client)
