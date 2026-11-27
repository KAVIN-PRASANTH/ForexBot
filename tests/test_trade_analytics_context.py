from src.meta.trader import _analytics_context_for_trade


def test_analytics_context_preserves_zero_risk_usd() -> None:
    signal = {
        "channel_name": "Forex_Trades_MyBillion",
        "trade_group_magic": 9001234,
        "lot_risk_usd": 0.0,
        "action": "SELL",
    }
    ctx = _analytics_context_for_trade(signal)
    assert ctx is not None
    assert ctx["lot_risk_usd"] == 0.0

