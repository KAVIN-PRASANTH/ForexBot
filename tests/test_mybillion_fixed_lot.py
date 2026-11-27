from src.config.settings import (
    ELIZFXACADEMY_TELEGRAM_PEER_ID,
    MYBILLIONFOREX_TELEGRAM_PEER_ID,
)
from src.parsers.channel_manager import channel_uses_risk_based_lot
from src.risk_management import get_risk_parameters, resolve_trade_lot


def test_my_billion_uses_risk_based_lot() -> None:
    assert channel_uses_risk_based_lot(MYBILLIONFOREX_TELEGRAM_PEER_ID)
    assert channel_uses_risk_based_lot("Forex_Trades_MyBillion")
    assert channel_uses_risk_based_lot("My Billion Forex Trade")


def test_eliz_uses_risk_based_lot() -> None:
    assert channel_uses_risk_based_lot(ELIZFXACADEMY_TELEGRAM_PEER_ID)
    assert channel_uses_risk_based_lot("Eliz FX Academy")


def test_my_billion_risk_parameters_is_70_usd() -> None:
    params = get_risk_parameters("Forex_Trades_MyBillion")
    assert params.fixed_risk_usd == 70.0
    assert params.default_lot_size == 0.10


def test_eliz_risk_parameters_is_70_usd() -> None:
    params = get_risk_parameters("Eliz FX Academy")
    assert params.fixed_risk_usd == 70.0
    assert params.default_lot_size == 0.10

