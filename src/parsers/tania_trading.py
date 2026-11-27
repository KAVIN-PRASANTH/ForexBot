"""
Parser for Tania Trading Academy signals (t.me/TaniaTradingAcademyOfficial).

Example BUY:
    🔔 New Signal: Gold/XAUUSD

    🔷 Buy: 4185 - 4187
    🔴 SL: 4179
    ✔️ TP1: 4193
    ✔️ TP2: 4206

Example SELL:
    🔔 New Signal: Gold/XAUUSD

    🔴 Sell: 4212.5 - 4215.5
    🔴 SL: 4222
    ✔️ TP1: 4205
    ✔️ TP2: 4190

Signal format:
  - Symbol: Gold/XAUUSD
  - Action: Buy or Sell
  - Entry: Range (e.g. 4185 - 4187) or single price
  - SL: Stop Loss
  - TPs: One or more Take Profit levels (TP1, TP2, ...)
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional

from .symbol_aliases import _SYMBOL_ALIASES

_NUMBER = r"(?:[\-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"

# Action + entry: "Buy: 4185 - 4187" or "Sell: 4212.5 - 4215.5" or single price
_ACTION_ENTRY = re.compile(
    rf"(?i)\b(bu+y+|se+l+)\s*[:@\-]?\s*({_NUMBER})(?:\s*[-–—to]+\s*({_NUMBER}))?"
)

# SL pattern: "SL: 4179" or "Stop Loss: 4179"
_SL_PATTERN = re.compile(
    rf"(?i)\b(?:stop\s*loss|sl)\s*[:@\-]?\s*({_NUMBER})\b"
)

# Individual TP pattern: "TP1: 4193" or "TP 1: 4193" or "TP: 4193"
_TP_PATTERN = re.compile(
    rf"(?i)\b(?:take\s*profit|tp)\s*(\d*)\s*[:@\-]?\s*({_NUMBER})\b"
)

# Non-signal filter (status updates, recaps, scorecards)
_STATUS_RECAP = re.compile(
    r"(?i)\b(?:scorecard|tp1\s*reached|tp2\s*reached|profit\s*running|"
    r"profit\s*currently\s*running|close\s*\d+%\s*of\s*the\s*trade|"
    r"take\s*some\s*profits|pips?\s*profit|markets\s*reopen|course\s*is\s*100%)\b"
)


def _normalize_text(message: str) -> str:
    text = unicodedata.normalize("NFKC", message or "")
    for ch in ("\u00a0", "\u202f", "\u2007", "\u2009", "\u200a", "\u3000"):
        text = text.replace(ch, " ")
    for ch in ("\u200b", "\u200c", "\u200d", "\ufeff"):
        text = text.replace(ch, "")
    # Remove markdown formatting characters
    text = re.sub(r"[*_`~]+", "", text)
    return text.strip()


def _normalize_symbol(raw_symbol: str) -> str:
    sym = re.sub(r"[\s\-/]+", "", str(raw_symbol or "")).upper()
    return _SYMBOL_ALIASES.get(sym, sym)


def _parse_price(raw: str) -> Optional[float]:
    try:
        return round(float(str(raw or "").replace(",", "").strip()), 5)
    except (TypeError, ValueError):
        return None


def is_tania_status_or_recap(message: str) -> bool:
    norm = _normalize_text(message)
    if not norm:
        return True
    return bool(_STATUS_RECAP.search(norm))


def parse_signal(message: str) -> Optional[Dict[str, Any]]:
    """Parse Tania Trading Academy signal message."""
    if is_tania_status_or_recap(message):
        return None

    norm = _normalize_text(message)

    # Find Action & Entry
    ae_match = _ACTION_ENTRY.search(norm)
    if not ae_match:
        return None

    action_raw = ae_match.group(1).upper()
    action = "BUY" if "BU" in action_raw else "SELL"

    e1 = _parse_price(ae_match.group(2))
    e2 = _parse_price(ae_match.group(3)) if ae_match.group(3) else e1
    if e1 is None or e2 is None:
        return None

    entry_min = min(e1, e2)
    entry_max = max(e1, e2)

    # In multi-leg execution, default entry is:
    # BUY: upper edge of zone (entry_max)
    # SELL: lower edge of zone (entry_min)
    entry_price = entry_max if action == "BUY" else entry_min

    # Find SL
    sl_match = _SL_PATTERN.search(norm)
    if not sl_match:
        return None
    sl = _parse_price(sl_match.group(1))
    if sl is None:
        return None

    # Find TPs in order
    tps: List[float] = []
    seen: set[float] = set()
    for match in _TP_PATTERN.finditer(norm):
        tp_val = _parse_price(match.group(2))
        if tp_val is not None and tp_val not in seen:
            seen.add(tp_val)
            tps.append(tp_val)

    if not tps:
        return None

    # Symbol resolution: Gold or XAUUSD in text
    symbol = "XAUUSD"
    if "XAU" in norm.upper() or "GOLD" in norm.upper():
        symbol = "XAUUSD"
    else:
        # Check other symbols
        sym_match = re.search(r"\b([A-Z]{3,6}(?:/[A-Z]{3,6})?)\b", norm)
        if sym_match:
            symbol = _normalize_symbol(sym_match.group(1).split("/")[0])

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
        "source": "TANIATRADING",
    }
