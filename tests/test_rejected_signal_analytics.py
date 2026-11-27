from unittest.mock import patch

from src.telegram.client import _record_rejected_signal


def test_record_rejected_signal_persists_terminal_row() -> None:
    rows = []

    parsed = {
        "action": "BUY",
        "symbol": "XAUUSD.s",
        "entry": 4526.79,
        "entry_min": 4526.79,
        "entry_max": 4526.79,
        "sl": 4607.444,
        "tp": [4561.5, 4602.0],
    }

    with (
        patch("src.telegram.client.TRADE_ANALYTICS_ENABLED", True),
        patch("src.telegram.client.new_log_id", return_value="rejected-id"),
        patch("src.telegram.client.append_trade_row", side_effect=rows.append),
    ):
        _record_rejected_signal(
            parsed,
            channel_name="collectivesignals9626",
            trade_magic=12345,
            reason="validation",
        )

    assert len(rows) == 1
    row = rows[0]
    assert row["log_id"] == "rejected-id"
    assert row["symbol"] == "XAUUSD.s"
    assert row["status"] == "REJECTED"
    assert row["win_loss"] == "REJECTED"
    assert row["send_ok"] is False
    assert row["closed_at_utc"]
    assert row["trade_magic"] == 12345
    assert row["entry_target_price"] == 4526.79
