"""
Lightweight filter so channel chat / recap posts are skipped before parsing.
Used by the dispatcher to avoid noisy "Failed to parse" logs on non-signals.
"""
from __future__ import annotations

import re

import unicodedata

_ACTION = re.compile(r"\b(buy|sell|long|short)\b", re.IGNORECASE)
_SL_HINT = re.compile(
    r"(?im)(^\s*sl\b|^\s*stop\s*loss\b|\bsl\b\s*[:@-]?|\bstop\s*loss\b\s*[:@-]?)",
)
_TP_HINT = re.compile(
    r"(?im)(^\s*tp\s*[\d¹²³⁴⁵⁶⁷⁸⁹]*\s*[:.]?|^\s*tp\s*:|\btp\s*[\d¹²³⁴⁵⁶⁷⁸⁹]*\b\s*[:@-]?|\btarget\s+\d+\s*[:@]?"
    r"|\btarget\s+profit\b|\btake\s+profit\b)",
)


def is_plausible_trade_post(message: str) -> bool:
    """
    True only if the text looks like a structured signal:
    has action (buy/sell/long/short), at least one digit, an SL hint, and a TP hint.
    """
    s = unicodedata.normalize("NFKD", message or "").strip()
    if len(s) < 12:
        return False
    if not _ACTION.search(s):
        return False
    if not re.search(r"\d", s):
        return False
    if not _SL_HINT.search(s):
        return False
    if not _TP_HINT.search(s):
        return False
    return True
