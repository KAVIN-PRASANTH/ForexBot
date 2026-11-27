"""Human-readable signal fields (e.g. zone in same order as the Telegram message)."""


def format_entry_zone_text(signal: dict) -> str:
    """
    Show entry range as written in the signal (first quote — second quote).
    Internally we still use entry_min / entry_max for math; this is for logs & Telegram only.
    """
    q1 = signal.get("entry_quote_first")
    q2 = signal.get("entry_quote_second")
    if q1 is not None and q2 is not None:
        if q1 == q2:
            return str(q1)
        return f"{q1} - {q2}"
    em = signal.get("entry_min")
    ex = signal.get("entry_max")
    if em is not None and ex is not None:
        if em == ex:
            return str(em)
        return f"{em} - {ex}"
    return "n/a"
