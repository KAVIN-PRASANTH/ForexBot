from types import SimpleNamespace
from unittest.mock import patch

from src.risk_management.entry_validator import OrderType, validate_entry_zone


def test_validate_entry_zone_ignores_zero_primary_tick_price() -> None:
    signal = {
        "action": "BUY",
        "symbol": "XAGUSD.s",
        "entry": 74.65035,
        "entry_min": 74.65035,
        "entry_max": 74.65035,
        "sl": 72.51016,
        "tp": [79.0, 83.0],
    }

    with (
        patch("src.risk_management.entry_validator.resolve_broker_symbol", return_value="XAGUSD.s"),
        patch("src.risk_management.entry_validator.mt5.symbol_select", return_value=True),
        patch(
            "src.risk_management.entry_validator.mt5.symbol_info_tick",
            return_value=SimpleNamespace(ask=0.0, bid=74.59, last=74.59),
        ),
        patch("src.risk_management.entry_validator.mt5.symbol_info", return_value=None),
    ):
        result = validate_entry_zone(signal)

    assert result.is_valid
    assert result.order_type == OrderType.MARKET
    assert result.current_price == 74.59
    assert result.price_status == "BETWEEN_ENTRY_AND_SL"


def test_exact_buy_entry_at_spread_crosses_entry_as_market() -> None:
    """Bid at posted entry with ask above should market-fill, not park a limit."""
    signal = {
        "action": "BUY",
        "symbol": "XAUUSD.s",
        "entry": 4533.0,
        "entry_min": 4533.0,
        "entry_max": 4533.0,
        "sl": 4529.0,
        "tp": [4537.0, 4542.0, 4550.0],
    }
    tick = SimpleNamespace(ask=4533.25, bid=4533.0, last=4533.0)

    with (
        patch("src.risk_management.entry_validator.resolve_broker_symbol", return_value="XAUUSD.s"),
        patch("src.risk_management.entry_validator.mt5.symbol_select", return_value=True),
        patch("src.risk_management.entry_validator.mt5.symbol_info_tick", return_value=tick),
        patch("src.risk_management.entry_validator.mt5.symbol_info", return_value=None),
    ):
        result = validate_entry_zone(signal)

    assert result.is_valid
    assert result.order_type == OrderType.MARKET
    assert result.price_status == "AT_ENTRY"


def test_validate_entry_zone_uses_raw_symbol_when_resolver_returns_none() -> None:
    signal = {
        "action": "BUY",
        "symbol": "XAUUSD",
        "entry": 4488.45,
        "entry_min": 4488.45,
        "entry_max": 4488.45,
        "sl": 4480.45,
        "tp": [4496.45],
    }
    tick = SimpleNamespace(ask=4488.45, bid=4488.2, last=4488.3)

    with (
        patch("src.risk_management.entry_validator.resolve_broker_symbol", return_value=None),
        patch("src.risk_management.entry_validator.mt5.symbol_select", return_value=True),
        patch("src.risk_management.entry_validator.mt5.symbol_info_tick", return_value=tick),
        patch("src.risk_management.entry_validator.mt5.symbol_info", return_value=None),
    ):
        result = validate_entry_zone(signal)

    assert result.is_valid
    assert result.order_type == OrderType.MARKET


def test_validate_entry_zone_rejects_when_all_mt5_prices_are_zero() -> None:
    signal = {
        "action": "BUY",
        "symbol": "XAGUSD.s",
        "entry": 74.65035,
        "entry_min": 74.65035,
        "entry_max": 74.65035,
        "sl": 72.51016,
        "tp": [79.0, 83.0],
    }

    with (
        patch("src.risk_management.entry_validator.resolve_broker_symbol", return_value="XAGUSD.s"),
        patch("src.risk_management.entry_validator.mt5.symbol_select", return_value=True),
        patch(
            "src.risk_management.entry_validator.mt5.symbol_info_tick",
            return_value=SimpleNamespace(ask=0.0, bid=0.0, last=0.0),
        ),
        patch("src.risk_management.entry_validator.mt5.symbol_info", return_value=None),
    ):
        result = validate_entry_zone(signal)

    assert not result.is_valid
    assert result.order_type == OrderType.INVALID
    assert result.price_status == "TICK_ERROR"
    assert "zero-priced" in result.reason


def test_validate_entry_zone_recovers_after_transient_zero_tick() -> None:
    signal = {
        "action": "BUY",
        "symbol": "XAUUSD.s",
        "entry": 4533.0,
        "entry_min": 4533.0,
        "entry_max": 4533.0,
        "sl": 4529.0,
        "tp": [4537.0, 4542.0, 4550.0],
    }

    with (
        patch("src.risk_management.entry_validator.resolve_broker_symbol", return_value="XAUUSD.s"),
        patch("src.risk_management.entry_validator.mt5.symbol_select", return_value=True),
        patch(
            "src.risk_management.entry_validator.mt5.symbol_info_tick",
            side_effect=[
                SimpleNamespace(ask=0.0, bid=0.0, last=0.0),
                SimpleNamespace(ask=4532.8, bid=4532.7, last=4532.75),
            ],
        ),
        patch("src.risk_management.entry_validator.mt5.symbol_info", return_value=None),
        patch("src.risk_management.entry_validator.time.sleep", return_value=None),
    ):
        result = validate_entry_zone(signal)

    assert result.is_valid
    assert result.order_type == OrderType.MARKET
    assert result.price_status == "BETWEEN_ENTRY_AND_SL"


def test_validate_entry_zone_eliz_alert_rejects_when_market_crossed_below_zone() -> None:
    signal = {
        "action": "BUY",
        "symbol": "GOLD.i#",
        "entry": 4475.0,
        "entry_min": 4475.0,
        "entry_max": 4475.0,
        "entry_check_min": 4475.0,
        "entry_check_max": 4476.0,
        "sl": 4467.0,
        "tp": [4483.0],
        "eliz_awaiting_levels": True,
    }

    with (
        patch("src.risk_management.entry_validator.resolve_broker_symbol", return_value="GOLD.i#"),
        patch("src.risk_management.entry_validator.mt5.symbol_select", return_value=True),
        patch(
            "src.risk_management.entry_validator.mt5.symbol_info_tick",
            return_value=SimpleNamespace(ask=4473.0, bid=4472.8, last=4472.9),
        ),
        patch("src.risk_management.entry_validator.mt5.symbol_info", return_value=None),
    ):
        result = validate_entry_zone(signal)

    assert not result.is_valid
    assert result.order_type == OrderType.INVALID
    assert result.message == "Entry is out of our zone"
    assert "already below Eliz alert check zone" in result.reason


def test_validate_entry_zone_eliz_alert_places_limit_when_market_above_zone() -> None:
    signal = {
        "action": "BUY",
        "symbol": "GOLD.i#",
        "entry": 4475.0,
        "entry_min": 4475.0,
        "entry_max": 4475.0,
        "entry_check_min": 4475.0,
        "entry_check_max": 4476.0,
        "sl": 4467.0,
        "tp": [4483.0],
        "eliz_awaiting_levels": True,
    }

    with (
        patch("src.risk_management.entry_validator.resolve_broker_symbol", return_value="GOLD.i#"),
        patch("src.risk_management.entry_validator.mt5.symbol_select", return_value=True),
        patch(
            "src.risk_management.entry_validator.mt5.symbol_info_tick",
            return_value=SimpleNamespace(ask=4503.04, bid=4502.8, last=4502.9),
        ),
        patch("src.risk_management.entry_validator.mt5.symbol_info", return_value=None),
    ):
        result = validate_entry_zone(signal)

    assert result.is_valid
    assert result.order_type == OrderType.LIMIT
    assert result.entry_price == 4475.0


def test_validate_entry_zone_eliz_sell_places_limit_when_market_below_zone() -> None:
    signal = {
        "action": "SELL",
        "symbol": "GOLD.i#",
        "entry": 4521.0,
        "entry_min": 4521.0,
        "entry_max": 4521.0,
        "entry_check_min": 4520.0,
        "entry_check_max": 4521.0,
        "sl": 4529.0,
        "tp": [4513.0],
        "eliz_awaiting_levels": True,
    }

    with (
        patch("src.risk_management.entry_validator.resolve_broker_symbol", return_value="GOLD.i#"),
        patch("src.risk_management.entry_validator.mt5.symbol_select", return_value=True),
        patch(
            "src.risk_management.entry_validator.mt5.symbol_info_tick",
            return_value=SimpleNamespace(ask=4518.0, bid=4517.8, last=4517.9),
        ),
        patch("src.risk_management.entry_validator.mt5.symbol_info", return_value=None),
    ):
        result = validate_entry_zone(signal)

    assert result.is_valid
    assert result.order_type == OrderType.LIMIT
    assert result.entry_price == 4521.0


def test_validate_entry_zone_eliz_sell_rejects_when_market_crossed_above_zone() -> None:
    signal = {
        "action": "SELL",
        "symbol": "GOLD.i#",
        "entry": 4521.0,
        "entry_min": 4521.0,
        "entry_max": 4521.0,
        "entry_check_min": 4520.0,
        "entry_check_max": 4521.0,
        "sl": 4529.0,
        "tp": [4513.0],
        "eliz_awaiting_levels": True,
    }

    with (
        patch("src.risk_management.entry_validator.resolve_broker_symbol", return_value="GOLD.i#"),
        patch("src.risk_management.entry_validator.mt5.symbol_select", return_value=True),
        patch(
            "src.risk_management.entry_validator.mt5.symbol_info_tick",
            return_value=SimpleNamespace(ask=4525.0, bid=4524.8, last=4524.9),
        ),
        patch("src.risk_management.entry_validator.mt5.symbol_info", return_value=None),
    ):
        result = validate_entry_zone(signal)

    assert not result.is_valid
    assert result.message == "Entry is out of our zone"
    assert "already above Eliz alert check zone" in result.reason


def test_validate_entry_zone_eliz_alert_executes_market_when_in_check_zone() -> None:
    signal = {
        "action": "BUY",
        "symbol": "GOLD.i#",
        "entry": 4475.0,
        "entry_min": 4475.0,
        "entry_max": 4475.0,
        "entry_check_min": 4475.0,
        "entry_check_max": 4476.0,
        "sl": 4467.0,
        "tp": [4483.0],
        "eliz_awaiting_levels": True,
    }

    with (
        patch("src.risk_management.entry_validator.resolve_broker_symbol", return_value="GOLD.i#"),
        patch("src.risk_management.entry_validator.mt5.symbol_select", return_value=True),
        patch(
            "src.risk_management.entry_validator.mt5.symbol_info_tick",
            return_value=SimpleNamespace(ask=4475.5, bid=4475.2, last=4475.3),
        ),
        patch("src.risk_management.entry_validator.mt5.symbol_info", return_value=None),
    ):
        result = validate_entry_zone(signal)

    assert result.is_valid
    assert result.order_type == OrderType.MARKET
    assert result.price_status == "IN_ZONE"
