"""
Parser for My Billion Forex Trade™ signals.

Example:
    #XAUUSD | Sell 4490.00
    Target 1 : 4486.00 | Target 2 : 4482.00 | Target 3 : 4476.00
    Stoploss : 4494.00

Exact entry (single price). Three targets → three legs. Target 1 triggers breakeven on
remaining positions; if price reaches Target 2 while entry orders are still unfilled,
those pendings are cancelled.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

from .symbol_aliases import _SYMBOL_ALIASES

_NUMBER = r"([\-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
# Channels sometimes stretch actions (e.g. sellllll, buuuuy).
_ACTION = r"(bu+y+|se+l+|lo+ng+|sho+rt+)"
_HEADER = re.compile(
    rf"#\s*([A-Z][A-Z0-9]{{2,9}})\s*\|\s*{_ACTION}\s*{_NUMBER}\b",
    re.IGNORECASE,
)
_TARGET = re.compile(
    rf"\btarget\s*\d+\s*[:@\-]?\s*{_NUMBER}\b",
    re.IGNORECASE,
)
_SL = re.compile(
    rf"\bstop\s*loss\s*[:@\-]?\s*{_NUMBER}\b",
    re.IGNORECASE,
)
_CLOSE_TRADE = re.compile(
    rf"\bclose\s+(?:the\s+)?trade\s+at\s*{_NUMBER}\b",
    re.IGNORECASE,
)


def _normalize_text(message: str) -> str:
    text = unicodedata.normalize("NFKC", message or "")
    for ch in ("\u00a0", "\u202f", "\u2007", "\u2009", "\u200a", "\u3000"):
        text = text.replace(ch, " ")
    for ch in ("\u200b", "\u200c", "\u200d", "\ufeff"):
        text = text.replace(ch, "")
    # Telegram bold/italic markers break #SYMBOL | Buy ENTRY header matching.
    text = re.sub(r"[*_`~]+", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _normalize_symbol(raw_symbol: str) -> str:
    sym = re.sub(r"[\s\-/]+", "", str(raw_symbol or "")).upper()
    return _SYMBOL_ALIASES.get(sym, sym)


def _parse_price(raw: str) -> Optional[float]:
    try:
        return float(str(raw or "").replace(",", "").strip())
    except ValueError:
        return None


def _normalize_action(raw: str) -> Optional[str]:
    token = str(raw or "").strip().lower()
    if re.fullmatch(r"bu+y*|lo+ng+", token):
        return "BUY"
    if re.fullmatch(r"se+l+|sho+rt+", token):
        return "SELL"
    return None


@dataclass(frozen=True)
class CloseSlValidation:
    """Whether a channel \"close the trade at\" price may tighten SL."""

    ok: bool
    reason: str


def is_my_billion_close_trade_message(message: str) -> bool:
    """True when text asks to close / trail SL at a numeric price."""
    if not message or not message.strip():
        return False
    return bool(_CLOSE_TRADE.search(_normalize_text(message)))


def is_my_billion_trade_message(message: str) -> bool:
    """True when text matches the #SYMBOL | Buy/Sell ENTRY header."""
    if not message or not message.strip():
        return False
    norm = _normalize_text(message)
    return bool(_HEADER.search(norm) and _SL.search(norm) and _TARGET.search(norm))


def parse_signal(message: str):
    if not is_my_billion_trade_message(message):
        return None

    norm = _normalize_text(message)
    header = _HEADER.search(norm)
    if not header:
        return None

    symbol = _normalize_symbol(header.group(1))
    action = _normalize_action(header.group(2))
    entry = _parse_price(header.group(3))
    if not action or entry is None:
        return None

    sl_match = _SL.search(norm)
    if not sl_match:
        return None
    sl = _parse_price(sl_match.group(1))
    if sl is None:
        return None

    tps: list[float] = []
    for match in _TARGET.finditer(norm):
        price = _parse_price(match.group(1))
        if price is not None:
            tps.append(price)
    seen: set[float] = set()
    tps = [tp for tp in tps if not (tp in seen or seen.add(tp))]
    if not tps:
        return None

    entry = round(entry, 5)
    if action == "BUY":
        if not (sl < entry and all(tp > entry for tp in tps)):
            return None
    else:
        if not (sl > entry and all(tp < entry for tp in tps)):
            return None

    return {
        "action": action,
        "symbol": symbol,
        "entry": entry,
        "entry_min": entry,
        "entry_max": entry,
        "entry_quote_first": entry,
        "entry_quote_second": entry,
        "sl": sl,
        "tp": tps,
        "source": "MYBILLIONFOREX",
    }


def parse_close_trade(message: str) -> Optional[dict]:
    """
    Parse \"Close The Trade At 4496.00\" (markdown/emoji tolerant).

    Returns ``new_sl`` and optional ``symbol`` / ``action`` when the same text
    includes a signal header (e.g. in a reply quote).
    """
    if not is_my_billion_close_trade_message(message):
        return None
    norm = _normalize_text(message)
    match = _CLOSE_TRADE.search(norm)
    if not match:
        return None
    new_sl = _parse_price(match.group(1))
    if new_sl is None:
        return None

    out: dict = {"new_sl": float(new_sl), "source": "MYBILLIONFOREX"}
    header = _HEADER.search(norm)
    if header:
        sym = _normalize_symbol(header.group(1))
        act = _normalize_action(header.group(2))
        if sym:
            out["symbol"] = sym
        if act:
            out["action"] = act
    return out


def parse_trade_header_context(message: str) -> Optional[dict]:
    """Extract symbol/action from a full or quoted My Billion signal header."""
    if not message or not message.strip():
        return None
    norm = _normalize_text(message)
    header = _HEADER.search(norm)
    if not header:
        return None
    symbol = _normalize_symbol(header.group(1))
    action = _normalize_action(header.group(2))
    if not symbol or not action:
        return None
    return {"symbol": symbol, "action": action}


def validate_close_sl_update(
    action: str,
    new_sl: float,
    current_sl: float,
    market_price: float,
) -> CloseSlValidation:
    """
  Validate trailing SL from a channel close instruction.

  BUY: new SL must be above current SL; market bid must be above new SL.
  SELL: new SL must be below current SL; market ask/bid must be below new SL.
    """
    side = str(action or "").strip().upper()
    if side not in {"BUY", "SELL"}:
        return CloseSlValidation(False, f"invalid action {action!r}")

    try:
        new_sl_f = float(new_sl)
        cur_sl = float(current_sl)
        mkt = float(market_price)
    except (TypeError, ValueError):
        return CloseSlValidation(False, "non-numeric SL or market price")

    if cur_sl <= 0:
        return CloseSlValidation(False, "position has no current SL")

    if side == "BUY":
        if new_sl_f <= cur_sl:
            return CloseSlValidation(
                False,
                f"BUY: new SL {new_sl_f} must be above current SL {cur_sl}",
            )
        if mkt <= new_sl_f:
            return CloseSlValidation(
                False,
                f"BUY: market {mkt} must be above new SL {new_sl_f}",
            )
    else:
        if new_sl_f >= cur_sl:
            return CloseSlValidation(
                False,
                f"SELL: new SL {new_sl_f} must be below current SL {cur_sl}",
            )
        if mkt >= new_sl_f:
            return CloseSlValidation(
                False,
                f"SELL: market {mkt} must be below new SL {new_sl_f}",
            )

    return CloseSlValidation(True, "ok")
