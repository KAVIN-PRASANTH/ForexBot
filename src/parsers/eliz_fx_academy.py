"""
Parser for Eliz FX Academy signals (two-step, dual-leg execution).

Keyword → next number (like My Billion):
  - After Buy/Sell (or Buying/Selling area): entry — single price or range
  - After SL: stop loss
  - After TP: take-profit (up to 2 TPs → 2 trades per signal)

Alert: place 2 trades with temp SL/TP unless SL is already in the message.
Full format: updates alert trades or standalone (up to 2 TPs for dual-leg placement).
"""
from __future__ import annotations

import os
import re
import unicodedata
from typing import Any, Dict, Optional

from src.risk_management.validator import ValidationResult

from .symbol_aliases import _SYMBOL_ALIASES

_NUMBER = r"([\-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
_NUMBER_SEARCH = re.compile(_NUMBER)
_ACTION = r"((?:for\s*)?bu+y+|(?:for\s*)?se+l+)"
_ACTION_SEARCH = re.compile(rf"\b{_ACTION}\b", re.IGNORECASE)
_SYMBOL_ACTION = re.compile(
    rf"\b([A-Z][A-Z0-9]{{2,9}})\s+{_ACTION}\b",
    re.IGNORECASE,
)
_BUYING_AREA = re.compile(
    rf"\b(?:buying|buy)\s+area\b",
    re.IGNORECASE,
)
_SELLING_AREA = re.compile(
    rf"\b(?:selling|sell)\s+area\b",
    re.IGNORECASE,
)
_DEFAULT_SYMBOL = "XAUUSD"

_KEYWORD_GAP = re.compile(
    r"^(?:[\s:|\-@]+|at\b|limit\b|market\b|stop\b)\s*",
    re.IGNORECASE,
)
# Trade status / profit recap — not a new entry signal.
_STATUS_RECAP = re.compile(
    r"\b(?:running|pips?\s+profit|profit\s+running|secured|booked|"
    r"target\s+(?:hit|achieved)|first\s+target|tp\s+hit|"
    r"achieved|congratulations|enjoy)\b",
    re.IGNORECASE,
)
_PIPS_AFTER_NUMBER = re.compile(r"^\s*pips?\b", re.IGNORECASE)
# Channel wording: ``GOLD BUY LIMIT 4453`` — place limit (or market in zone); no TP1 pre-cancel.
_EXPLICIT_BUY_LIMIT = re.compile(r"\bbu+y+\s+limit\b", re.IGNORECASE)
_EXPLICIT_SELL_LIMIT = re.compile(r"\bse+l+\s+limit\b", re.IGNORECASE)

ELIZ_ALERT_TEMP_OFFSET = 8.0
ELIZ_ALERT_FIXED_LOT = float(os.getenv("ELIZ_ALERT_FIXED_LOT", "0.10"))
ELIZ_ALERT_ZONE_OFFSET = 1.0
ELIZ_MAX_ENTRY_SL_POINTS = 10.0


def _normalize_line(line: str) -> str:
    text = unicodedata.normalize("NFKC", line or "")
    text = re.sub(r"[*_`~]+", "", text)
    for ch in ("\u00a0", "\u202f", "\u2007", "\u2009", "\u200a", "\u3000"):
        text = text.replace(ch, " ")
    for ch in ("\u200b", "\u200c", "\u200d", "\ufeff"):
        text = text.replace(ch, "")
    return re.sub(r"\s+", " ", text).strip()


def _normalize_lines(message: str) -> list[str]:
    return [ln for ln in (_normalize_line(part) for part in (message or "").splitlines()) if ln]


def _normalize_text(message: str) -> str:
    lines = _normalize_lines(message)
    return " ".join(lines) if lines else ""


def _normalize_symbol(raw_symbol: str) -> str:
    sym = re.sub(r"[\s\-/]+", "", str(raw_symbol or "")).upper()
    return _SYMBOL_ALIASES.get(sym, sym)


def _round_price(value: float) -> float:
    return round(float(value), 5)


def _parse_price(raw: str) -> Optional[float]:
    try:
        return _round_price(float(str(raw or "").replace(",", "").strip()))
    except (TypeError, ValueError):
        return None


def _normalize_action(raw: str) -> Optional[str]:
    action = re.sub(r"[^a-z]", "", str(raw or "").casefold())
    if action.startswith("for"):
        action = action[3:]
    if re.fullmatch(r"bu+y+", action):
        return "BUY"
    if re.fullmatch(r"se+l+", action):
        return "SELL"
    return None


def message_has_explicit_limit_order(message: str) -> bool:
    """True when the post says ``BUY LIMIT`` or ``SELL LIMIT`` (order-type hint)."""
    norm = _normalize_text(message)
    if not norm:
        return False
    return bool(_EXPLICIT_BUY_LIMIT.search(norm) or _EXPLICIT_SELL_LIMIT.search(norm))


def is_eliz_status_or_recap_message(message: str) -> bool:
    """True for profit updates like ``GOLD BUY RUNNING 260 Pips Profit``."""
    norm = _normalize_text(message)
    if not norm:
        return False
    return bool(_STATUS_RECAP.search(norm))


def _next_price_match(pos: int, text: str) -> Optional[re.Match[str]]:
    """Next numeric price, skipping pip counts (e.g. ``260 Pips``)."""
    search_from = pos
    while search_from < len(text):
        tail = text[search_from:]
        while tail:
            stripped = _KEYWORD_GAP.sub("", tail, count=1)
            if stripped == tail:
                break
            tail = stripped
            search_from += len(text[search_from:]) - len(tail)
        match = _NUMBER_SEARCH.search(text, search_from)
        if not match:
            return None
        after = text[match.end() :]
        if _PIPS_AFTER_NUMBER.match(after):
            search_from = match.end()
            continue
        return match
    return None


def _next_number_after(pos: int, text: str) -> Optional[float]:
    match = _next_price_match(pos, text)
    if not match:
        return None
    return _parse_price(match.group(1))


def _entry_prices_after(pos: int, text: str) -> Optional[tuple[float, float]]:
    """Single price or range: returns (first_quote, second_quote)."""
    match = _next_price_match(pos, text)
    if not match:
        return None
    first = _parse_price(match.group(1))
    if first is None:
        return None
    after = match.end()
    gap = re.match(r"^\s*(?:-|to|/)\s*", text[after:], re.IGNORECASE)
    if gap:
        second_match = _next_price_match(after + gap.end(), text)
        if second_match:
            second = _parse_price(second_match.group(1))
            if second is not None:
                return first, second
    return first, first


def _range_low_high(first: float, second: float) -> tuple[float, float]:
    return min(first, second), max(first, second)


def _edge_entry(action: str, low: float, high: float) -> float:
    return low if action == "SELL" else high


def _parse_sl(norm: str) -> Optional[float]:
    match = re.search(r"\bsl\b", norm, re.IGNORECASE)
    if not match:
        return None
    return _next_number_after(match.end(), norm)


def _parse_first_tp(norm: str) -> Optional[float]:
    match = re.search(r"\btp\b", norm, re.IGNORECASE)
    if not match:
        return None
    return _next_number_after(match.end(), norm)


def _parse_all_tps(norm: str, max_tps: int = 2) -> list[float]:
    """Extract up to *max_tps* take-profit values from the normalized text."""
    tps: list[float] = []
    search_from = 0
    while len(tps) < max_tps:
        match = re.search(r"\btp\b", norm[search_from:], re.IGNORECASE)
        if not match:
            break
        abs_end = search_from + match.end()
        val = _next_number_after(abs_end, norm)
        if val is not None:
            tps.append(val)
        search_from = abs_end + 1
    return tps


def _find_symbol_action_entry(
    norm: str,
) -> Optional[tuple[str, str, float, float, float, float]]:
    """
    Return symbol, action, low, high, quote_first, quote_second.
    Supports GOLD BUY 4453, GOLD BUY LIMIT 4453-4454, Buying area 4453-4454.
    """
    area_match = _BUYING_AREA.search(norm)
    if area_match:
        action = "BUY"
        symbol = _DEFAULT_SYMBOL
        prices = _entry_prices_after(area_match.end(), norm)
        if not prices:
            return None
        first, second = prices
    else:
        area_match = _SELLING_AREA.search(norm)
        if area_match:
            action = "SELL"
            symbol = _DEFAULT_SYMBOL
            prices = _entry_prices_after(area_match.end(), norm)
            if not prices:
                return None
            first, second = prices
        else:
            header = _SYMBOL_ACTION.search(norm)
            if not header:
                return None
            symbol = _normalize_symbol(header.group(1))
            action = _normalize_action(header.group(2))
            if not action:
                return None
            prices = _entry_prices_after(header.end(), norm)
            if not prices:
                return None
            first, second = prices

    low, high = _range_low_high(first, second)
    return symbol, action, low, high, first, second


def alert_zone_for_single_price(action: str, price: float) -> tuple[float, float]:
    px = _round_price(price)
    offset = float(ELIZ_ALERT_ZONE_OFFSET)
    if str(action).upper() == "SELL":
        return _round_price(px - offset), px
    return px, _round_price(px + offset)


def temp_sl_tp_for_alert(
    action: str, entry: float, offset: float = ELIZ_ALERT_TEMP_OFFSET
) -> tuple[float, list[float]]:
    px = _round_price(entry)
    dist = float(offset)
    if str(action).upper() == "SELL":
        return _round_price(px + dist), [_round_price(px - dist), _round_price(px - dist * 2)]
    return _round_price(px - dist), [_round_price(px + dist), _round_price(px + dist * 2)]


def alert_entry_matches_full(alert_entry: float, full: Dict[str, Any]) -> bool:
    try:
        alert = round(float(alert_entry), 5)
    except (TypeError, ValueError):
        return False
    low, high = full_entry_range(full)
    if low is None or high is None:
        return False
    action = str(full.get("action") or "").upper()
    edge = _edge_entry(action, low, high)
    if abs(alert - round(edge, 5)) <= 1e-4:
        return True
    return low - 1e-4 <= alert <= high + 1e-4


def full_entry_range(full: Dict[str, Any]) -> tuple[Optional[float], Optional[float]]:
    try:
        first = float(full.get("entry_quote_first"))
        second = float(full.get("entry_quote_second"))
    except (TypeError, ValueError):
        return None, None
    return _range_low_high(first, second)


def price_in_full_entry_range(price: float, full: Dict[str, Any]) -> bool:
    low, high = full_entry_range(full)
    if low is None or high is None:
        return False
    px = round(float(price), 5)
    return low - 1e-4 <= px <= high + 1e-4


def _levels_direction_ok(action: str, entry: float, sl: float, tp: float) -> bool:
    if action == "BUY":
        return sl < entry and tp > entry
    return sl > entry and tp < entry


def _alert_signal_base(
    *,
    action: str,
    symbol: str,
    entry: float,
    check_min: float,
    check_max: float,
    quote_first: float,
    quote_second: float,
    sl: float,
    tp: list[float],
    temp_sl_tp: bool,
) -> Dict[str, Any]:
    return {
        "action": action,
        "symbol": symbol,
        "entry": entry,
        "entry_min": entry,
        "entry_max": entry,
        "entry_check_min": check_min,
        "entry_check_max": check_max,
        "entry_quote_first": quote_first,
        "entry_quote_second": quote_second,
        "sl": sl,
        "tp": tp,
        "source": "ELIZFXACADEMY",
        "eliz_phase": "alert",
        "eliz_awaiting_levels": True,
        "eliz_temp_sl_tp": temp_sl_tp,
        "lot_size": ELIZ_ALERT_FIXED_LOT,
        "lot_method": "eliz_alert_fixed",
    }


def _build_alert_from_header(
    header: tuple[str, str, float, float, float, float],
    *,
    sl_override: Optional[float] = None,
) -> Dict[str, Any]:
    symbol, action, low, high, first, second = header
    entry = _edge_entry(action, low, high)
    is_range = abs(first - second) > 1e-4
    if is_range:
        check_min, check_max = low, high
    else:
        check_min, check_max = alert_zone_for_single_price(action, entry)

    if sl_override is not None:
        sl = _round_price(sl_override)
        temp_sl, temp_tp = temp_sl_tp_for_alert(action, entry)
        tp = temp_tp
        temp_flag = False
    else:
        sl, tp = temp_sl_tp_for_alert(action, entry)
        temp_flag = True

    return _alert_signal_base(
        action=action,
        symbol=symbol,
        entry=_round_price(entry),
        check_min=_round_price(check_min),
        check_max=_round_price(check_max),
        quote_first=_round_price(first),
        quote_second=_round_price(second),
        sl=sl,
        tp=tp,
        temp_sl_tp=temp_flag,
    )


def parse_alert_line(message: str) -> Optional[Dict[str, Any]]:
    """
    Alert: symbol+Buy/Sell+entry, Buying/Selling area, or GOLD BUY LIMIT range.
    Multi-line allowed when SL is on a second line (real SL, still awaits TP).
    """
    if not message or not message.strip():
        return None
    if is_eliz_status_or_recap_message(message):
        return None

    lines = _normalize_lines(message)
    if not lines:
        return None
    norm = " ".join(lines)

    header = _find_symbol_action_entry(norm)
    if not header:
        return None

    sl_override = _parse_sl(norm)
    tp_present = _parse_first_tp(norm) is not None
    if tp_present:
        return None
    if len(lines) > 1 and sl_override is None:
        return None

    return _build_alert_from_header(header, sl_override=sl_override)


def parse_full_signal(message: str) -> Optional[Dict[str, Any]]:
    """Full format: entry after Buy/Sell, SL after SL, first TP after first TP."""
    if not message or not message.strip():
        return None
    if is_eliz_status_or_recap_message(message):
        return None

    norm = _normalize_text(message)
    header = _find_symbol_action_entry(norm)
    if not header:
        return None

    symbol, action, low, high, first, second = header
    entry = _edge_entry(action, low, high)

    sl = _parse_sl(norm)
    if sl is None:
        return None

    tps = _parse_all_tps(norm, max_tps=2)
    if not tps:
        return None

    for t in tps:
        if not _levels_direction_ok(action, entry, sl, t):
            return None

    entry = _round_price(entry)
    sl = _round_price(sl)
    tps_rounded = [_round_price(t) for t in tps]
    first = _round_price(first)
    second = _round_price(second)
    return {
        "action": action,
        "symbol": symbol,
        "entry": entry,
        "entry_min": entry,
        "entry_max": entry,
        "entry_quote_first": first,
        "entry_quote_second": second,
        "sl": sl,
        "tp": tps_rounded,
        "source": "ELIZFXACADEMY",
        "eliz_phase": "full",
    }


def classify_eliz_message(message: str) -> Optional[Dict[str, Any]]:
    explicit_limit = message_has_explicit_limit_order(message)
    full = parse_full_signal(message)
    if full:
        out = {"kind": "full", **full}
        if explicit_limit:
            out["eliz_explicit_limit"] = True
        return out
    alert = parse_alert_line(message)
    if alert:
        out = {"kind": "alert", **alert}
        if explicit_limit:
            out["eliz_explicit_limit"] = True
        return out
    return None


def parse_signal(message: str):
    return parse_full_signal(message)


def eliz_reference_entry(signal: Dict[str, Any]) -> Optional[float]:
    entry = signal.get("entry")
    if isinstance(entry, (int, float)) and float(entry) > 0:
        return float(entry)
    entry_min = signal.get("entry_min")
    entry_max = signal.get("entry_max")
    if isinstance(entry_min, (int, float)) and isinstance(entry_max, (int, float)):
        return (float(entry_min) + float(entry_max)) / 2.0
    if isinstance(entry_min, (int, float)):
        return float(entry_min)
    if isinstance(entry_max, (int, float)):
        return float(entry_max)
    return None


def eliz_entry_sl_distance(entry: float, sl: float) -> float:
    return abs(float(entry) - float(sl))


def check_eliz_entry_sl_distance(
    entry: float,
    sl: float,
    *,
    max_points: float = ELIZ_MAX_ENTRY_SL_POINTS,
) -> Optional[str]:
    dist = eliz_entry_sl_distance(entry, sl)
    if dist > float(max_points):
        return (
            f"Eliz entry/SL distance too wide: {dist:.2f} > {max_points:.2f} "
            f"(max {max_points:.0f} points)"
        )
    return None


def validate_eliz_alert_signal(signal: Optional[Dict[str, Any]]) -> ValidationResult:
    errors: list[str] = []
    warnings: list[str] = []
    if not signal:
        errors.append("Signal is None")
        return ValidationResult(False, errors, warnings)
    action = signal.get("action")
    if action not in {"BUY", "SELL"}:
        errors.append("Invalid or missing action")
    symbol = signal.get("symbol")
    if not symbol or not isinstance(symbol, str):
        errors.append("Invalid or missing symbol")
    entry = signal.get("entry")
    if not isinstance(entry, (int, float)) or float(entry) <= 0:
        errors.append("Invalid or missing entry")
    if not errors:
        sl = signal.get("sl")
        ref = eliz_reference_entry(signal)
        if isinstance(sl, (int, float)) and ref is not None:
            msg = check_eliz_entry_sl_distance(ref, float(sl))
            if msg:
                errors.append(msg)
    return ValidationResult(len(errors) == 0, errors, warnings)


def validate_eliz_signal(signal: Optional[Dict[str, Any]]) -> ValidationResult:
    from src.risk_management.validator import validate_signal

    if signal is None:
        return ValidationResult(False, ["Signal is None"], [])

    if signal.get("eliz_awaiting_levels"):
        base = validate_eliz_alert_signal(signal)
    else:
        base = validate_signal(signal)

    if not base.is_valid:
        return base

    sl = signal.get("sl")
    ref = eliz_reference_entry(signal)
    if not isinstance(sl, (int, float)) or ref is None:
        return base

    msg = check_eliz_entry_sl_distance(ref, float(sl))
    if msg and msg not in base.errors:
        return ValidationResult(False, list(base.errors) + [msg], base.warnings)
    return base


def eliz_second_tp(signal: Dict[str, Any]) -> Optional[float]:
    tps = list(signal.get("tp") or [])
    if len(tps) < 2:
        return None
    try:
        return round(float(tps[1]), 5)
    except (TypeError, ValueError):
        return None


def first_tp_only(full: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(full)
    tps = list(full.get("tp") or [])
    out["tp"] = tps[:2]  # Keep up to 2 TPs for dual-leg execution
    out["eliz_phase"] = "full_standalone"
    return out
