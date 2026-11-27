"""
Parser for WOLF TRADING PREMIUM (VIP)™ signals.

Example BUY:
    📊BUY#XAUUSD (GOLD) ARIUND@ 4210-4205

    ✅ TP¹  : 4215
    ✅ TP² :  4220
    ✅ TP³ :  4225++

    ❌ SL  :4198

Example SELL:
    📊SELL#XAUUSD (GOLD) BELOW@ 4187-4193

    ✅ TP¹  : 4180
    ✅ TP² :  4170
    ✅ TP³ :  4160++

    ❌ SL  :4202

Signal format:
  - Header: 📊BUY#XAUUSD (GOLD) ARIUND@ / BELOW@ <entry_low>-<entry_high>
  - TPs: Multiple TP levels with unicode superscripts (TP¹, TP², TP³ : <price>++)
  - SL: ❌ SL :<price>
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional

from .symbol_aliases import _SYMBOL_ALIASES

_NUMBER = r"(?:[\-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"

# Header pattern: action + symbol + keyword + range
_HEADER_PATTERN = re.compile(
    rf"(?i)\b(bu+y+|se+l+)\s*(?:#|\b)\s*([A-Z]{{3,6}})?(?:\s*\([A-Z0-9\s]+\))?\s*"
    rf"(?:ariund|around|below|above|at|zone)?\s*@?\s*({_NUMBER})\s*[-–—to]+\s*({_NUMBER})"
)

# Individual TP line: "TP¹ : 4180" or "TP1 : 4180" or "TP : 4180"
# Trailing + characters like "4160++" are stripped.
_TP_PATTERN = re.compile(
    rf"(?i)\btp\s*[\d¹²³⁴⁵⁶⁷⁸⁹]*\s*[:@\-]?\s*({_NUMBER})\s*\+*"
)

# SL pattern: "SL :4202" or "Stop Loss : 4202"
_SL_PATTERN = re.compile(
    rf"(?i)\b(?:stop\s*loss|sl)\s*[:@\-]?\s*({_NUMBER})\b"
)

# Status/recap filter
_STATUS_RECAP = re.compile(
    r"(?i)\b(?:safe\s*trader|profit\s*book|trail\s*sl|exit\s*small\s*loss|"
    r"tp\d*\s*hit|pips?\s*profit|channel\s*performance|total\s*profit|"
    r"accuracy|send\s*screen\s*shot|account\s*active|referral\s*link|"
    r"always\s*trail\s*your\s*stoploss|gold\s*(?:again\s*)?(?:buy|sell)\s*now\s*@)\b"
)


def _normalize_text(message: str) -> str:
    # Use NFKD to decompose superscripts (¹ -> 1) while cleaning whitespace
    text = unicodedata.normalize("NFKC", message or "")
    for ch in ("\u00a0", "\u202f", "\u2007", "\u2009", "\u200a", "\u3000"):
        text = text.replace(ch, " ")
    for ch in ("\u200b", "\u200c", "\u200d", "\ufeff"):
        text = text.replace(ch, "")
    text = re.sub(r"[*_`~]+", "", text)
    return text.strip()


def _normalize_symbol(raw_symbol: str) -> str:
    sym = re.sub(r"[\s\-/]+", "", str(raw_symbol or "")).upper()
    return _SYMBOL_ALIASES.get(sym, sym)


def _parse_price(raw: str) -> Optional[float]:
    try:
        cleaned = str(raw or "").replace(",", "").replace("+", "").strip()
        return round(float(cleaned), 5)
    except (TypeError, ValueError):
        return None


def is_wolf_status_or_recap(message: str) -> bool:
    norm = _normalize_text(message)
    if not norm:
        return True
    # If it's a quick alert without TP/SL (e.g. "Gold buy now@4210")
    if not _SL_PATTERN.search(norm) or not _TP_PATTERN.search(norm):
        return True
    return False


def parse_signal(message: str) -> Optional[Dict[str, Any]]:
    """Parse WOLF TRADING PREMIUM (VIP) signal message."""
    if is_wolf_status_or_recap(message):
        return None

    norm = _normalize_text(message)

    header = _HEADER_PATTERN.search(norm)
    if not header:
        return None

    action_raw = header.group(1).upper()
    action = "BUY" if "BU" in action_raw else "SELL"

    raw_sym = header.group(2)
    symbol = "XAUUSD"
    if raw_sym:
        symbol = _normalize_symbol(raw_sym)
    elif "XAU" in norm.upper() or "GOLD" in norm.upper():
        symbol = "XAUUSD"

    e1 = _parse_price(header.group(3))
    e2 = _parse_price(header.group(4))
    if e1 is None or e2 is None:
        return None

    entry_min = min(e1, e2)
    entry_max = max(e1, e2)

    # In multi-leg execution, default entry is:
    # BUY: upper edge of zone (entry_max)
    # SELL: lower edge of zone (entry_min)
    entry_price = entry_max if action == "BUY" else entry_min

    sl_match = _SL_PATTERN.search(norm)
    if not sl_match:
        return None
    sl = _parse_price(sl_match.group(1))
    if sl is None:
        return None

    tps: List[float] = []
    seen: set[float] = set()
    for match in _TP_PATTERN.finditer(norm):
        tp_val = _parse_price(match.group(1))
        if tp_val is not None and tp_val not in seen:
            seen.add(tp_val)
            tps.append(tp_val)

    if not tps:
        return None

    # Validate logical direction
    if action == "BUY":
        if sl >= entry_min:
            return None
        if not any(tp > entry_max for tp in tps):
            return None
    else:
        if sl <= entry_max:
            return None
        if not any(tp < entry_min for tp in tps):
            return None

    return {
        "symbol": symbol,
        "action": action,
        "entry": round(entry_price, 5),
        "entry_min": round(entry_min, 5),
        "entry_max": round(entry_max, 5),
        "entry_quote_first": round(e1, 5),
        "entry_quote_second": round(e2, 5),
        "sl": round(sl, 5),
        "tp": [round(t, 5) for t in tps],
        "source": "WOLFTRADING",
    }
