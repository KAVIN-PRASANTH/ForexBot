from unittest.mock import patch

from src.meta.trader import (
    _entry_execution_plan,
    _telegram_approved_entry,
    _telegram_approved_market_entry,
)
from src.risk_management.entry_validator import OrderType


def test_telegram_approved_market_detected() -> None:
    signal = {
        "order_type": "MARKET",
        "price_status": "IN_ZONE",
        "execution_price": 4534.44,
    }
    assert _telegram_approved_market_entry(signal)


@patch("src.meta.trader.validate_entry_zone")
def test_entry_plan_honors_telegram_market(mock_validate) -> None:
    signal = {
        "order_type": "MARKET",
        "price_status": "IN_ZONE",
        "execution_price": 4534.44,
        "symbol": "XAUUSD",
        "action": "SELL",
        "entry_min": 4534.0,
        "entry_max": 4535.0,
    }
    plan = _entry_execution_plan(signal, 4534.48)
    mock_validate.assert_not_called()
    assert plan.order_type == OrderType.MARKET
    assert plan.entry_price == 4534.44


def test_telegram_approved_limit_detected() -> None:
    signal = {
        "order_type": "LIMIT",
        "price_status": "ABOVE_ENTRY",
        "execution_price": 4533.0,
    }
    assert _telegram_approved_entry(signal)


@patch("src.meta.trader.validate_entry_zone")
def test_entry_plan_honors_telegram_limit(mock_validate) -> None:
    signal = {
        "order_type": "LIMIT",
        "price_status": "ABOVE_ENTRY",
        "execution_price": 4533.0,
        "symbol": "XAUUSD",
        "action": "BUY",
        "entry_min": 4533.0,
        "entry_max": 4533.0,
    }
    plan = _entry_execution_plan(signal, 4540.0)
    mock_validate.assert_not_called()
    assert plan.order_type == OrderType.LIMIT
    assert plan.entry_price == 4533.0


@patch("src.meta.trader.validate_entry_zone")
def test_entry_plan_falls_back_to_validator(mock_validate) -> None:
    from src.risk_management.entry_validator import EntryZoneResult

    mock_validate.return_value = EntryZoneResult(
        is_valid=True,
        order_type=OrderType.PENDING,
        entry_price=4535.0,
        current_price=4534.48,
        price_status="ABOVE_ZONE",
        message="pending",
        reason="test",
    )
    signal = {"symbol": "XAUUSD", "action": "SELL", "entry_min": 4534.0, "entry_max": 4535.0}
    plan = _entry_execution_plan(signal, 4534.48)
    mock_validate.assert_called_once()
    assert plan.order_type == OrderType.PENDING
