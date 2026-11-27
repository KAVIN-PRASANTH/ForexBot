from src import mt5_symbols


def test_resolve_xauusd_can_use_broker_gold_symbol(monkeypatch) -> None:
    mt5_symbols._cache.clear()
    mt5_symbols._persisted_alias_map = {}
    mt5_symbols._set_symbol_catalog(["GOLD.i#"])

    monkeypatch.setattr(mt5_symbols, "_selectable", lambda symbol: symbol == "GOLD.i#")

    assert mt5_symbols.resolve_broker_symbol("XAUUSD") == "GOLD.i#"


def test_resolve_usoil_uses_persisted_broker_alias_when_mt5_cannot_verify(monkeypatch) -> None:
    mt5_symbols._cache.clear()
    mt5_symbols._persisted_alias_map = {"USOIL": "OILCash#"}
    mt5_symbols._set_symbol_catalog([])

    monkeypatch.setattr(mt5_symbols, "_selectable", lambda symbol: False)

    assert mt5_symbols.resolve_broker_symbol("USOIL") == "OILCash#"


def test_resolved_alias_map_includes_usoil_when_parser_aliases_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(mt5_symbols, "_PARSER_SIGNAL_ALIASES", {})

    aliases = mt5_symbols._resolved_alias_map(["OILCash#"])

    assert aliases["USOIL"] == "OILCash#"
    assert aliases["WTI"] == "OILCash#"


def test_justmarkets_gold_sort_prefers_xauusd_c_over_xaugbp_c(monkeypatch) -> None:
    """On JustMarkets, XAUUSD.c must be chosen over XAUGBP.c/XAUJPY.c for GOLD and XAUUSD."""
    mt5_symbols._cache.clear()
    mt5_symbols._persisted_alias_map = {}
    catalog = ["XAUGBP.c", "XAUJPY.c", "XAUUSD.c"]
    mt5_symbols._set_symbol_catalog(catalog)

    monkeypatch.setattr(mt5_symbols, "_selectable", lambda symbol: symbol in catalog)

    assert mt5_symbols.resolve_broker_symbol("GOLD") == "XAUUSD.c"
    assert mt5_symbols.resolve_broker_symbol("XAUUSD") == "XAUUSD.c"
    assert mt5_symbols.resolve_broker_symbol("XAU") == "XAUUSD.c"


def test_justmarkets_catalog_candidates_scoring() -> None:
    """Verify that _catalog_candidates_for_names ranks XAUUSD.c first over XAUGBP.c."""
    names = ["XAUGBP.c", "XAUJPY.c", "XAUUSD.c"]
    candidates = mt5_symbols._catalog_candidates_for_names(names, ("xauusd", "gold", "xau"), target="XAUUSD")
    assert candidates[0] == "XAUUSD.c"

    candidates_gold = mt5_symbols._catalog_candidates_for_names(names, ("gold", "xauusd", "xau"), target="GOLD")
    assert candidates_gold[0] == "XAUUSD.c"


def test_xm_gold_sort_prefers_gold_i_hash(monkeypatch) -> None:
    """On XM, GOLD.i# must be chosen over XAUEUR.i# and non-tradable variants."""
    mt5_symbols._cache.clear()
    mt5_symbols._persisted_alias_map = {}
    catalog = ["BarrickGold", "GOLD.i#", "GOLD24-7.i#", "XAUEUR.i#", "XAUJPY.i#"]
    mt5_symbols._set_symbol_catalog(catalog)

    monkeypatch.setattr(mt5_symbols, "_selectable", lambda symbol: symbol in catalog)

    assert mt5_symbols.resolve_broker_symbol("GOLD") == "GOLD.i#"
    assert mt5_symbols.resolve_broker_symbol("XAUUSD") == "GOLD.i#"

