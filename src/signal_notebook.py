"""
Append-only local notebook for trading signals only (alert/single and full formats).

Channel chat, TP recaps, and other non-signal posts are not stored here.
Each entry records whether the signal was executed in MT5 or not, with a reason on failure.
"""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

_LOCK = threading.Lock()

# Relative to repository root (parent of ``src/``).
_DEFAULT_REL_PATH = Path("data") / "signal_notebook.txt"


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def notebook_path(rel_path: Optional[Path] = None) -> Path:
    return project_root() / (rel_path or _DEFAULT_REL_PATH)


def day_marker_path(rel_path: Optional[Path] = None) -> Path:
    nb = notebook_path(rel_path)
    return nb.parent / ".signal_notebook_last_date"


def _format_day_header(day: datetime) -> str:
    line = day.strftime("%A, %d %B %Y")
    bar = "=" * 80
    return f"{bar}\n  {line}\n{bar}\n\n"


def _format_time_only(now: datetime) -> str:
    return now.strftime("%H:%M:%S")


def _format_tp_list(tps: Iterable[Any]) -> str:
    values: list[str] = []
    for raw in tps:
        try:
            values.append(str(round(float(raw), 5)))
        except (TypeError, ValueError):
            continue
    return " / ".join(values) if values else "—"


def _format_entry_zone(parsed: Optional[Dict[str, Any]]) -> str:
    if not parsed:
        return "—"
    entry = parsed.get("entry")
    emin = parsed.get("entry_min")
    emax = parsed.get("entry_max")
    qf = parsed.get("entry_quote_first")
    qs = parsed.get("entry_quote_second")
    if qf is not None and qs is not None:
        try:
            a, b = round(float(qf), 5), round(float(qs), 5)
            if a != b:
                return f"{a}-{b}"
            return str(a)
        except (TypeError, ValueError):
            pass
    if emin is not None and emax is not None:
        try:
            lo, hi = round(float(emin), 5), round(float(emax), 5)
            if lo != hi:
                return f"{lo}-{hi}"
            return str(lo)
        except (TypeError, ValueError):
            pass
    if entry is not None:
        try:
            return str(round(float(entry), 5))
        except (TypeError, ValueError):
            pass
    return "—"


def signal_format_label(parsed: Optional[Dict[str, Any]]) -> str:
    """Eliz alert = single; Eliz full / My Billion complete signal = full."""
    if not parsed:
        return "unknown"
    phase = str(parsed.get("eliz_phase") or "").strip().lower()
    if phase == "alert" or parsed.get("eliz_awaiting_levels"):
        return "single (alert)"
    if phase in ("full", "full_standalone"):
        return "full"
    return "full"


def format_signal_block(
    parsed: Optional[Dict[str, Any]],
    *,
    raw_message: str = "",
) -> str:
    """Human-readable signal lines for the notebook body."""
    if raw_message and raw_message.strip():
        return raw_message.strip()

    if not parsed:
        return "(no parsed signal)"

    lines: list[str] = []
    action = parsed.get("action") or "?"
    symbol = parsed.get("symbol") or "?"
    lines.append(f"{symbol} {action} @ {_format_entry_zone(parsed)}")
    sl = parsed.get("sl")
    if sl is not None:
        try:
            lines.append(f"SL {round(float(sl), 5)}")
        except (TypeError, ValueError):
            lines.append(f"SL {sl}")
    tps = parsed.get("tp") or []
    if tps:
        lines.append(f"TP {_format_tp_list(tps)}")
    return "\n".join(lines)


def _reason_label(reason: str) -> str:
    labels = {
        "validation": "Signal validation failed",
        "entry": "Entry zone / price check failed",
        "risk": "Lot sizing / risk check failed",
        "duplicate": "Duplicate signal (same fingerprint)",
        "parse_failed": "Parser could not read signal",
        "eliz_no_tp": "Eliz full format missing TP",
        "eliz_sl_distance": "Eliz entry–SL distance too wide",
        "mt5_connection": "MT5 not connected",
        "mt5_symbol": "Symbol not found on MT5",
        "mt5_price": "Could not read market price from MT5",
        "mt5_symbol_info": "Could not read symbol info from MT5",
        "mt5_no_tp": "No take-profit in signal",
        "mt5_entry": "Entry zone invalid at execution time",
        "mt5_risk": "Lot sizing rejected at execution",
        "mt5_rejected": "MT5 rejected all orders",
        "mt5_exception": "MT5 execution thread error",
        "executed": "Executed in MT5",
    }
    key = str(reason or "").strip().lower()
    return labels.get(key, reason or "Not placed")


def _ensure_day_header(path: Path, marker_path: Path, now: datetime) -> None:
    today = now.strftime("%Y-%m-%d")
    path.parent.mkdir(parents=True, exist_ok=True)
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    last = ""
    if marker_path.is_file():
        try:
            last = marker_path.read_text(encoding="utf-8").strip()
        except OSError:
            last = ""
    if last == today and path.is_file() and path.stat().st_size > 0:
        return
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        if path.stat().st_size > 0:
            fh.write("\n")
        fh.write(_format_day_header(now))
    marker_path.write_text(today, encoding="utf-8")


def append_signal_record(
    *,
    channel_name: str,
    executed: bool,
    reason: str,
    detail: str = "",
    parsed: Optional[Dict[str, Any]] = None,
    raw_message: str = "",
    mt5_tickets: Optional[Iterable[int]] = None,
    rel_path: Optional[Path] = None,
) -> None:
    """
    Append one signal record (executed or not). Thread-safe; survives bot restarts.

    Only call this for parsed alert/single or full-format signals — not channel chat or recaps.
    """
    now = datetime.now()
    path = notebook_path(rel_path)
    marker = day_marker_path(rel_path)

    time_s = _format_time_only(now)
    status = "EXECUTED" if executed else "NOT PLACED"
    fmt = signal_format_label(parsed)
    signal_text = format_signal_block(parsed, raw_message=raw_message)
    channel = str(channel_name or "").strip() or "unknown"

    body = [
        f"{time_s} | {status} | {fmt}",
        f"Channel: {channel}",
        "Signal:",
        signal_text,
    ]
    if executed:
        body.append(f"MT5: {_reason_label(reason)}")
        tickets = [int(t) for t in (mt5_tickets or []) if t]
        if tickets:
            body.append(f"Tickets: {', '.join(str(t) for t in tickets)}")
    else:
        body.append(f"Reason: {_reason_label(reason)}")
    detail_s = str(detail or "").strip()
    if detail_s:
        body.append("Details:")
        for line in detail_s.splitlines():
            body.append(f"  {line.rstrip()}")
    body.append("-" * 80)
    entry = "\n".join(body) + "\n\n"

    with _LOCK:
        try:
            _ensure_day_header(path, marker, now)
            with path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(entry)
        except OSError as exc:
            print(f"WARNING: signal notebook append failed: {exc}")


def append_not_placed_signal(
    *,
    channel_name: str,
    reason: str,
    detail: str = "",
    parsed: Optional[Dict[str, Any]] = None,
    raw_message: str = "",
    rel_path: Optional[Path] = None,
) -> None:
    """Backward-compatible alias for a not-placed signal record."""
    append_signal_record(
        channel_name=channel_name,
        executed=False,
        reason=reason,
        detail=detail,
        parsed=parsed,
        raw_message=raw_message,
        rel_path=rel_path,
    )
