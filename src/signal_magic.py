"""Unique MT5 magic number per Telegram message so SL/TP management stays per-signal."""
import zlib

# Separates channels in the high bits; message mix avoids collisions per post.
_SOURCE_BASE = {
    "TOPTRADINGSIGNALS": 6_000_000,
    "MYBILLIONFOREX": 7_000_000,
    "ELIZFXACADEMY": 8_000_000,
    "TANIATRADING": 9_000_000,
    "WOLFTRADING": 10_000_000,
}


def magic_base_for_source(source: str) -> int:
    key = (source or "UNKNOWN").upper()
    return _SOURCE_BASE.get(key, 5_000_000)


def is_magic_for_source(magic: int, source: str) -> bool:
    """True when ``magic`` belongs to the bot-managed range for ``source``."""
    base = magic_base_for_source(source)
    return base <= int(magic) < base + 0xFFFF


def is_eliz_magic(magic: int) -> bool:
    """True for trade magic numbers allocated to Eliz FX Academy signals."""
    return is_magic_for_source(magic, "ELIZFXACADEMY")


def trade_group_magic(chat_id: int, message_id: int, source: str) -> int:
    """
    Stable magic for all orders from one Telegram message (all legs share it).
    Different messages / channels get different values.
    """
    key = (source or "UNKNOWN").upper()
    base = magic_base_for_source(key)
    mix = zlib.crc32(f"{chat_id}:{message_id}:{key}".encode()) & 0xFFFF
    return int(base + mix)


def default_magic_for_source(source: str) -> int:
    """Fallback if Telegram metadata was not attached (e.g. tests)."""
    return magic_base_for_source(source) if (source or "").upper() in _SOURCE_BASE else 912_345
