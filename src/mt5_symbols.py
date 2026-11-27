"""Helpers for mapping logical symbols to broker-specific MT5 symbols."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import MetaTrader5 as mt5
try:
    from src.parsers.symbol_aliases import _SYMBOL_ALIASES as _PARSER_SIGNAL_ALIASES
except Exception:
    _PARSER_SIGNAL_ALIASES = {}

_cache: dict[str, str] = {}
_persisted_alias_map: dict[str, str] | None = None
_catalog_names: list[str] = []
_catalog_loaded = False
_ROOT_DIR = Path(__file__).resolve().parents[1]
_CACHE_DIR = _ROOT_DIR / "cache"
_CATALOG_PATH = _CACHE_DIR / "mt5_symbols.json"
_SYMBOL_ALIASES: dict[str, tuple[str, ...]] = {
    # Metals: some brokers expose gold as GOLD.i# instead of XAUUSD, or XAUUSD.c on JustMarkets.
    "gold": ("gold", "xauusd", "xau"),
    "xau": ("xauusd", "gold", "xau"),
    "xauusd": ("xauusd", "gold", "xau"),
    # Energies: XM exposes US oil as OILCash# instead of USOIL/WTI.
    "usoil": ("usoil", "oil", "oilcash", "wti", "wtiusd", "xtiusd"),
    "wti": ("usoil", "oil", "oilcash", "wti", "wtiusd", "xtiusd"),
    "wtiusd": ("usoil", "oil", "oilcash", "wti", "wtiusd", "xtiusd"),
    "xtiusd": ("usoil", "oil", "oilcash", "wti", "wtiusd", "xtiusd"),
    "oil": ("oil", "oilcash", "usoil", "wti", "wtiusd", "xtiusd"),
    "oilcash": ("oilcash", "oil", "usoil", "wti", "wtiusd", "xtiusd"),
    "ukoil": ("ukoil", "brent", "brentcash", "xbrusd"),
    "brent": ("brent", "brentcash", "ukoil", "xbrusd"),
    "xbrusd": ("brent", "brentcash", "ukoil", "xbrusd"),
    # Index names vary a lot across brokers.
    "nas100": ("nas100", "nasdaq", "us100", "ustec", "ndx100"),
    "nasdaq": ("nas100", "nasdaq", "us100", "ustec", "ndx100"),
    "ndx100": ("nas100", "nasdaq", "us100", "ustec", "ndx100"),
}


def _normalize_symbol_key(symbol: str) -> str:
    return "".join(ch.lower() for ch in str(symbol or "") if ch.isalnum())


def _logical_symbol_for(symbol: str) -> str:
    raw = str(symbol or "").strip().upper()
    if not raw:
        return raw
    return str(_PARSER_SIGNAL_ALIASES.get(raw, raw) or raw).strip().upper()


def _selectable(symbol: str) -> bool:
    try:
        info = mt5.symbol_info(symbol)
        if info is not None:
            return True
        return bool(mt5.symbol_select(symbol, True))
    except Exception:
        return False


def _search_keys_for(symbol: str) -> tuple[str, ...]:
    ordered: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        raw = str(value or "").strip()
        if not raw:
            return
        key = _normalize_symbol_key(raw)
        if key in seen:
            return
        seen.add(key)
        ordered.append(raw)

    raw = str(symbol or "").strip()
    logical = _logical_symbol_for(raw)
    add(raw)
    add(logical)
    for parser_key in _parser_keys_for_logical(logical):
        add(parser_key)

    for value in tuple(ordered):
        aliases = _SYMBOL_ALIASES.get(_normalize_symbol_key(value))
        if aliases:
            for alias in aliases:
                add(alias)

    return tuple(ordered)


def _load_symbol_catalog() -> list[str]:
    global _catalog_loaded, _catalog_names
    if _catalog_loaded:
        return _catalog_names

    try:
        payload = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
        symbols = payload.get("symbols") or []
        _catalog_names = [
            str(item.get("name", "")).strip()
            for item in symbols
            if str(item.get("name", "")).strip()
        ]
    except FileNotFoundError:
        _catalog_names = []
    except Exception:
        _catalog_names = []

    _catalog_loaded = True
    return _catalog_names


def _set_symbol_catalog(names: list[str]) -> None:
    global _catalog_loaded, _catalog_names
    _catalog_names = names
    _catalog_loaded = True
    _cache.clear()


def _score_symbol_candidate(
    name: str,
    search_keys: Any,
    target: str = "",
) -> Optional[tuple]:
    norm = _normalize_symbol_key(name)
    if not norm:
        return None
    tgt = _normalize_symbol_key(target)
    ordered_keys: list[str] = []
    seen: set[str] = set()
    if tgt:
        ordered_keys.append(tgt)
        seen.add(tgt)
    for raw_k in (search_keys or ()):
        k = _normalize_symbol_key(raw_k)
        if k and k not in seen:
            seen.add(k)
            ordered_keys.append(k)

    best = None
    usd_penalty = 0 if "usd" in norm else 1
    for idx, k in enumerate(ordered_keys):
        delta = len(norm) - len(k)
        if norm == k:
            s = (0, idx, 0, 0, len(name), name)
        elif norm.startswith(k):
            s = (1, -len(k), idx, usd_penalty, delta, len(name), name)
        elif norm.endswith(k):
            s = (2, -len(k), idx, delta, len(name), name)
        elif k in norm:
            s = (3, -len(k), idx, delta, len(name), name)
        else:
            continue
        if best is None or s < best:
            best = s
    return best


def _catalog_candidates_for_names(
    names: list[str],
    search_keys: Any,
    target: str = "",
) -> list[str]:
    scored: list[tuple] = []
    for name in names:
        score = _score_symbol_candidate(name, search_keys, target=target)
        if score is not None:
            scored.append(score)

    scored.sort()
    return [item[-1] for item in scored]


def _all_known_aliases() -> list[str]:
    aliases: set[str] = set()
    for alias, logical in _PARSER_SIGNAL_ALIASES.items():
        if alias:
            aliases.add(str(alias).strip().upper())
        if logical:
            aliases.add(str(logical).strip().upper())
    for key, group in _SYMBOL_ALIASES.items():
        if key:
            aliases.add(str(key).strip().upper())
        for alias in group:
            if alias:
                aliases.add(str(alias).strip().upper())
    return sorted(aliases)


def _parser_keys_for_logical(logical: str) -> tuple[str, ...]:
    """Parser alias keys (e.g. GOLD) that map to the same logical symbol (e.g. XAUUSD)."""
    target = str(logical or "").strip().upper()
    if not target:
        return ()
    keys = [target]
    for alias, mapped in _PARSER_SIGNAL_ALIASES.items():
        if str(mapped or "").strip().upper() == target:
            keys.append(str(alias).strip().upper())
    return tuple(dict.fromkeys(k for k in keys if k))


def _resolved_alias_map(names: list[str]) -> dict[str, str]:
    alias_map: dict[str, str] = {}
    for alias in _all_known_aliases():
        search_keys = tuple(_search_keys_for(alias))
        candidates = _catalog_candidates_for_names(names, search_keys, target=alias)
        if candidates:
            alias_map[alias] = candidates[0]
    # Signals use XAUUSD; many brokers list gold as GOLD.i# with alias GOLD only.
    gold = alias_map.get("GOLD")
    if gold and "XAUUSD" not in alias_map:
        alias_map["XAUUSD"] = gold
    return alias_map


def _load_persisted_alias_map() -> dict[str, str]:
    global _persisted_alias_map
    if _persisted_alias_map is not None:
        return _persisted_alias_map
    try:
        payload = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
        raw_map = payload.get("resolved_aliases") or {}
        _persisted_alias_map = {
            str(k).strip().upper(): str(v).strip()
            for k, v in raw_map.items()
            if str(k).strip() and str(v).strip()
        }
    except Exception:
        _persisted_alias_map = {}
    return _persisted_alias_map


def _resolve_from_persisted_aliases(
    symbol: str,
    *,
    require_selectable: bool = True,
) -> Optional[str]:
    alias_map = _load_persisted_alias_map()
    if not alias_map:
        return None
    logical = _logical_symbol_for(symbol)
    for key in _parser_keys_for_logical(logical):
        candidate = alias_map.get(key)
        if candidate and (not require_selectable or _selectable(candidate)):
            return candidate
    return None


def refresh_symbol_catalog() -> int:
    """
    Fetch all available MT5 symbols and persist them to ``cache/mt5_symbols.json``.
    Returns the number of symbols exported.
    """
    symbols = mt5.symbols_get() or []
    names = sorted(
        {
            str(getattr(item, "name", "") or "").strip()
            for item in symbols
            if str(getattr(item, "name", "") or "").strip()
        }
    )
    resolved_aliases = _resolved_alias_map(names)
    aliases_by_symbol: dict[str, list[str]] = {}
    for alias, target in resolved_aliases.items():
        aliases_by_symbol.setdefault(target, []).append(alias)

    global _persisted_alias_map
    _persisted_alias_map = {
        str(k).strip().upper(): str(v).strip()
        for k, v in resolved_aliases.items()
        if str(k).strip() and str(v).strip()
    }

    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_symbols": len(names),
        "resolved_aliases": resolved_aliases,
        "symbols": [
            {
                "name": name,
                "normalized": _normalize_symbol_key(name),
                "aliases": aliases_by_symbol.get(name, []),
            }
            for name in names
        ],
    }
    _CATALOG_PATH.write_text(
        json.dumps(payload, ensure_ascii=True, indent=2),
        encoding="utf-8",
    )
    _set_symbol_catalog(names)
    return len(names)


def symbol_catalog_path() -> Path:
    return _CATALOG_PATH


def _catalog_candidates(search_keys: Any, target: str = "") -> list[str]:
    names = _load_symbol_catalog()
    if not names:
        return []
    return _catalog_candidates_for_names(names, search_keys, target=target)


def resolve_broker_symbol(symbol: Optional[str]) -> Optional[str]:
    """
    Resolve a logical parser symbol like XAUUSD or EURUSD to the broker-specific
    MT5 symbol (for example XAUUSD.s / EURUSD.s) when the broker uses a suffix.
    """
    raw = str(symbol or "").strip()
    if not raw:
        return symbol

    cache_key = _normalize_symbol_key(raw)
    cached = _cache.get(cache_key)
    if cached:
        if _selectable(cached):
            return cached
        _cache.pop(cache_key, None)

    persisted = _resolve_from_persisted_aliases(raw)
    if persisted:
        _cache[cache_key] = persisted
        return persisted

    if _selectable(raw):
        _cache[cache_key] = raw
        return raw

    for variant in _search_keys_for(raw):
        if variant == raw:
            continue
        if _selectable(variant):
            _cache[cache_key] = variant
            return variant

    search_keys = tuple(_search_keys_for(raw))
    for candidate in _catalog_candidates(search_keys, target=raw):
        if _selectable(candidate):
            _cache[cache_key] = candidate
            return candidate

    try:
        candidates = []
        seen_names: set[str] = set()
        for variant in _search_keys_for(raw):
            for item in mt5.symbols_get(f"*{variant}*") or []:
                name = str(getattr(item, "name", "") or "").strip()
                if not name or name in seen_names:
                    continue
                seen_names.add(name)
                candidates.append(name)
        if not candidates:
            candidates = [
                str(getattr(item, "name", "") or "").strip()
                for item in (mt5.symbols_get() or [])
                if str(getattr(item, "name", "") or "").strip()
            ]
    except Exception:
        candidates = []

    scored_names = _catalog_candidates_for_names(candidates, search_keys, target=raw)
    for candidate in scored_names:
        if _selectable(candidate):
            _cache[cache_key] = candidate
            return candidate

    persisted = _resolve_from_persisted_aliases(raw)
    if persisted:
        _cache[cache_key] = persisted
        return persisted

    persisted = _resolve_from_persisted_aliases(raw, require_selectable=False)
    if persisted:
        return persisted

    return raw if _selectable(raw) else None
