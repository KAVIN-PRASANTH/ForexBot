"""
Parser for Top Trading Signals channel (t.me/top_tradingsignals).

Format example:
    📉AUD-NZD Free Signal!⭕Sell!—#AUDNZD strong bearish displacement...
    🟢Stop Loss: 1.2148
    🟢Take Profit: 1.2103
    🟢Entry: 1.2128
    🟢Time Frame: 3H

Signal format:
  - Symbol and action (Buy/Sell) in first line
  - Entry price after "Entry:" keyword
  - Stop Loss after "Stop Loss:" keyword
  - Take Profit(s) after "Take Profit:" keyword (may be single or multiple separated by /)
  - Time frame after "Time Frame:" keyword (optional)
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Optional

from src.risk_management.validator import ValidationResult

from .symbol_aliases import _SYMBOL_ALIASES

_NUMBER = r"(?:[\-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
_ACTION = r"(bu+y+|se+l+)"
_ACTION_SEARCH = re.compile(rf"\b{_ACTION}\b", re.IGNORECASE)

# Symbol from #SYMBOL or SYMBOL-PAIR patterns (e.g., #AUDNZD, AUD-NZD, #EURUSD, EUR-USD, EURUSD)
# Allow 3-6 letter symbols (e.g., EUR, USD, EURUSD, XAUUSD)
_SYMBOL_PATTERN = re.compile(
    r"#([A-Z]{3,6})\b|([A-Z]{3,6})\b(?=\s+(?:buy|sell|buys?|sell)|[\s:$])|([A-Z]{3,4})\s*-\s*([A-Z]{3,4})(?=[\s\W]|$)",
    re.IGNORECASE,
)

# Keyword patterns for extracting values
_ENTRY_PATTERN = re.compile(rf"entry\s*[:@\-]?\s*({_NUMBER})\b", re.IGNORECASE)
_SL_PATTERN = re.compile(rf"(?:stop\s+loss|sl)\s*[:@\-]?\s*({_NUMBER})\b", re.IGNORECASE)
# Support "Take Profit: val1 / val2" or "TP: val1 / val2"
_TP_PATTERN = re.compile(rf"(?:take\s+profit|tp)\s*[:@\-]?\s*((?:{_NUMBER})(?:\s*/\s*(?:{_NUMBER}))*)", re.IGNORECASE)
_TIMEFRAME_PATTERN = re.compile(r"(?:time\s+frame|tf)\s*[:@\-]?\s*([A-Z0-9]+)", re.IGNORECASE)

# Status/recap patterns - skip these
_STATUS_RECAP = re.compile(
    r"\b(?:running|pips?\s+profit|profit\s+running|secured|booked|"
    r"target\s+(?:hit|achieved)|congratulations|closed|hit)\b",
    re.IGNORECASE,
)


def _normalize_line(line: str) -> str:
    """Remove emojis and normalize whitespace."""
    text = unicodedata.normalize("NFKC", line or "")
    # Remove emoji and special chars but keep letters/numbers/symbols
    text = re.sub(r"[^\x00-\x7F\u0080-\u00FF0-9a-zA-Z\s\-.:/@#%]", "", text)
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


def _parse_price(raw: str) -> Optional[float]:
    try:
        return round(float(str(raw or "").replace(",", "").strip()), 5)
    except (TypeError, ValueError):
        return None


def _normalize_action(raw: str) -> Optional[str]:
    action = re.sub(r"[^a-z]", "", str(raw or "").casefold())
    if re.fullmatch(r"bu+y+", action):
        return "BUY"
    if re.fullmatch(r"se+l+", action):
        return "SELL"
    return None


def is_status_or_recap_message(message: str) -> bool:
    """True for profit updates or closed trade notifications."""
    norm = _normalize_text(message)
    if not norm:
        return False
    return bool(_STATUS_RECAP.search(norm))


def parse_signal(message: str) -> Optional[Dict[str, Any]]:
    """
    Parse a Top Trading Signals channel message.
    
    Returns a signal dict or None if parsing fails or message is a status update.
    Signal dict includes:
      - symbol (str): trading pair (e.g., "AUDNZD")
      - action (str): "BUY" or "SELL"
      - entry (float): entry price
      - sl (float): stop loss price
      - tp (list[float]): take profit price(s)
      - timeframe (str, optional): e.g., "3H", "4H", "D"
      - execution_price (float, optional): if already in execution zone
      - is_exact_entry (bool): True when entry is a single exact price (not a zone)
    """
    if not message:
        return None

    # Skip status/recap messages
    if is_status_or_recap_message(message):
        return None

    norm_text = _normalize_text(message)
    if not norm_text:
        return None

    # Extract symbol - look for #SYMBOL first, then SYMBOL-PAIR, then plain SYMBOL
    # Prioritize #SYMBOL pattern to avoid matching action words like "Buy"
    symbol_match = None
    raw_symbol = None
    
    # Try #SYMBOL pattern first
    hash_pattern = re.compile(r"#([A-Z]{3,6})\b", re.IGNORECASE)
    hash_match = hash_pattern.search(norm_text)
    if hash_match:
        raw_symbol = hash_match.group(1)
    else:
        # Try SYMBOL-PAIR pattern (EUR-USD, AUD-NZD)
        pair_pattern = re.compile(r"\b([A-Z]{3,4})\s*-\s*([A-Z]{3,4})(?=[\s\W]|$)", re.IGNORECASE)
        pair_match = pair_pattern.search(norm_text)
        if pair_match:
            raw_symbol = pair_match.group(1) + pair_match.group(2)
        else:
            # Try plain symbol - exclude action words
            plain_pattern = re.compile(r"\b([A-Z]{3,6})\b(?!\s+(?:area|zone|level|signal))", re.IGNORECASE)
            # Search but skip action matches
            for plain_match in plain_pattern.finditer(norm_text):
                candidate = plain_match.group(1).upper()
                if candidate not in ("BUY", "SELL", "SHORT", "LONG"):
                    raw_symbol = candidate
                    break
    
    symbol = _normalize_symbol(raw_symbol) if raw_symbol else None
    if not symbol:
        return None

    # Extract action (Buy or Sell)
    action_match = _ACTION_SEARCH.search(norm_text)
    if not action_match:
        return None
    
    action = _normalize_action(action_match.group(1))
    if not action:
        return None

    # Extract entry price
    entry_match = _ENTRY_PATTERN.search(norm_text)
    if not entry_match:
        return None
    entry = _parse_price(entry_match.group(1))
    if entry is None:
        return None

    # Extract stop loss
    sl_match = _SL_PATTERN.search(norm_text)
    if not sl_match:
        return None
    sl = _parse_price(sl_match.group(1))
    if sl is None:
        return None

    # Validate entry and SL are different
    if entry == sl:
        return None

    # Extract take profit (may have multiple values separated by /)
    tp_match = _TP_PATTERN.search(norm_text)
    if not tp_match:
        return None
    
    tp_text = tp_match.group(1)
    tp_values = []
    for tp_str in str(tp_text).split("/"):
        tp_price = _parse_price(tp_str.strip())
        if tp_price is not None:
            tp_values.append(tp_price)
    
    if not tp_values:
        return None

    # Extract timeframe (optional)
    timeframe = None
    tf_match = _TIMEFRAME_PATTERN.search(norm_text)
    if tf_match:
        timeframe = tf_match.group(1).upper()

    return {
        "symbol": symbol,
        "action": action,
        "entry": entry,
        "entry_min": entry,
        "entry_max": entry,
        "sl": sl,
        "tp": tp_values,
        "source": "TOPTRADINGSIGNALS",
        "timeframe": timeframe or "H1",
        "is_exact_entry": True,
        "legs": [
            {"tp": tp, "ratio": 1.0 / len(tp_values), "breakeven_on_this": i == 0}
            for i, tp in enumerate(tp_values)
        ],
    }
