import os
from app.db.models.trade import Trade


def test_trade_model_uses_configured_table() -> None:
    expected = os.getenv("D1_TABLE_NAME", "justmarket")
    assert Trade.__tablename__ == expected


def test_trade_model_round_trip() -> None:
    row = {
        "log_id": "abc-123",
        "placed_at_ist": "2026-05-06 15:30:00",
        "symbol": "XAUUSD",
        "action": "BUY",
        "channel_name": "collectivesignals9626",
        "risk_usd": "10.00",
        "lot_size": "0.02",
        "send_ok": "true",
        "status": "OPEN",
    }

    trade = Trade.from_row(row)
    payload = trade.as_row_dict()

    assert payload["log_id"] == "abc-123"
    assert payload["symbol"] == "XAUUSD"
    assert payload["send_ok"] is True
    assert payload["status"] == "OPEN"
    assert payload["placed_at_ist"] == "2026-05-06 15:30:00"
    assert payload["placed_at_utc"] == "2026-05-06 15:30:00"


def test_trade_model_auto_heals_win_loss() -> None:
    row = {
        "log_id": "heal-1",
        "symbol": "GOLD",
        "status": "OPEN",
    }
    trade = Trade.from_row(row)
    trade.apply_updates({"status": "CLOSED", "reward_usd": 15.50})
    payload = trade.as_row_dict()
    assert payload["status"] == "CLOSED"
    assert payload["win_loss"] == "WIN"

    trade.apply_updates({"status": "CLOSED", "reward_usd": -10.00, "win_loss": None})
    payload2 = trade.as_row_dict()
    assert payload2["win_loss"] == "LOSS"
