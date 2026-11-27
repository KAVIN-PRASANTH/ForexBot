from src.parsers.channel_manager import get_parser_for_channel
from src.parsers.my_billion_forex import is_my_billion_trade_message, parse_signal
from src.parsers.plausibility import is_plausible_trade_post
from src.meta.trader import _tp_levels_for_monitor
from src.risk_management.validator import validate_signal

SAMPLE = """
#XAUUSD | Sell 4490.00
Target 1 : 4486.00 | Target 2 : 4482.00 | Target 3 : 4476.00
Stoploss : 4494.00
"""

BUY_SAMPLE = """
#XAUUSD | Buy 4476.00
Target 1 : 4480.00 | Target 2 : 4484.00 | Target 3 : 4490.00
Stoploss : 4472.00
"""


def test_plausible_and_parse_sell_signal() -> None:
    assert is_plausible_trade_post(SAMPLE)
    assert is_my_billion_trade_message(SAMPLE)
    signal = parse_signal(SAMPLE)
    assert signal == {
        "action": "SELL",
        "symbol": "XAUUSD",
        "entry": 4490.0,
        "entry_min": 4490.0,
        "entry_max": 4490.0,
        "entry_quote_first": 4490.0,
        "entry_quote_second": 4490.0,
        "sl": 4494.0,
        "tp": [4486.0, 4482.0, 4476.0],
        "source": "MYBILLIONFOREX",
    }
    result = validate_signal(signal)
    assert result.is_valid, result.errors


def test_tp_monitor_levels_target1_be_target2_cancel() -> None:
    signal = parse_signal(SAMPLE)
    tp_be, tp_cancel = _tp_levels_for_monitor(signal)
    assert tp_be == 4486.0
    assert tp_cancel == 4482.0


def test_parse_buy_signal() -> None:
    signal = parse_signal(BUY_SAMPLE)
    assert signal is not None
    assert signal["action"] == "BUY"
    assert signal["tp"] == [4480.0, 4484.0, 4490.0]
    tp_be, tp_cancel = _tp_levels_for_monitor(signal)
    assert tp_be == 4480.0
    assert tp_cancel == 4484.0


def test_parser_registered_by_peer_id() -> None:
    from src.config.settings import MYBILLIONFOREX_TELEGRAM_PEER_ID, MYBILLION_PREMIUM_PEER_ID

    assert get_parser_for_channel(MYBILLIONFOREX_TELEGRAM_PEER_ID) is parse_signal
    assert get_parser_for_channel(MYBILLION_PREMIUM_PEER_ID) is parse_signal


def test_parser_registered_for_mybillion_premium_variants() -> None:
    for name in (
        "Forex_Trades_MyBillion",
        "My Billion Forex Trade",
        "MY BILLION FX PREMIUM",
        "MY BILLION FX PREMIUM™",
        "My Billion Premium",
        "mybillion premium",
        "mybillion preminu",
    ):
        assert get_parser_for_channel(name) is parse_signal, f"Failed for channel {name}"


def test_risk_parameters_for_mybillion_premium() -> None:
    from src.config.settings import MYBILLION_PREMIUM_PEER_ID
    from src.risk_management.risk_rules import get_risk_parameters

    for ch in (MYBILLION_PREMIUM_PEER_ID, "MY BILLION FX PREMIUM", "My Billion Premium", "mybillion premium", "mybillion preminu"):
        params = get_risk_parameters(ch)
        assert params.default_lot_size == 0.10, f"Failed lot size for {ch}"
        assert params.fixed_risk_usd == 70.0, f"Failed risk usd for {ch}"




def test_target_hit_recap_is_not_trade_message() -> None:
    recap = (
        "\U0001f947\u00a0 #XAUUSD | 4512.00 To 4508.00\n\n"
        "\U0001f4b8 That's 400$ Per Lot \u00a0\u2714\ufe0f\n\n"
        "FIRST TARGET IS ACHIEVED \U0001f3af"
    )
    assert not is_my_billion_trade_message(recap)
    assert parse_signal(recap) is None


def test_telegram_bold_markdown_parses() -> None:
    bold = (
        "**\U0001f947 **#XAUUSD** | Buy 4555.00 \u2705 Target 1 : 4560.00 | "
        "Target 2 : 4565.00 | Target 3 : 4570.00 \u2757\ufe0f Stoploss : 4550.00**"
    )
    assert is_my_billion_trade_message(bold)
    signal = parse_signal(bold)
    assert signal is not None
    assert signal["action"] == "BUY"
    assert signal["entry"] == 4555.0
    assert signal["tp"] == [4560.0, 4565.0, 4570.0]
    assert signal["sl"] == 4550.0


def test_stretched_sell_action_parses() -> None:
    stretched = (
        "#XAUUSD | sellllll 4490.00 "
        "Target 1 : 4486.00 | Target 2 : 4482.00 | Target 3 : 4476.00 "
        "Stoploss : 4494.00"
    )
    assert is_my_billion_trade_message(stretched)
    signal = parse_signal(stretched)
    assert signal is not None
    assert signal["action"] == "SELL"
    assert signal["entry"] == 4490.0


def test_stretched_buy_action_parses() -> None:
    stretched = (
        "#XAUUSD | buuuuy 4476.00 "
        "Target 1 : 4480.00 | Target 2 : 4484.00 | Target 3 : 4490.00 "
        "Stoploss : 4472.00"
    )
    assert is_my_billion_trade_message(stretched)
    signal = parse_signal(stretched)
    assert signal is not None
    assert signal["action"] == "BUY"


def test_live_channel_message_with_nbsp_parses() -> None:
    live = (
        "\U0001f947\u00a0 #XAUUSD | Buy \u00a0\u00a04533.00\n\n"
        "\u2705 Target 1 : 4537.00 | Target 2 : 4542.00 | Target 3 : 4550.00\n\n"
        "\u2757\ufe0f Stoploss :\u00a04529.00"
    )
    assert is_my_billion_trade_message(live)
    signal = parse_signal(live)
    assert signal is not None
    assert signal["entry"] == 4533.0


def test_validate_rejects_typo_wide_sl_distance() -> None:
    typo = """
#XAUUSD | Sell 4388.00
Target 1 : 4384.00 | Target 2 : 4380.00 | Target 3 : 4370.00
Stoploss : 4492.00
"""
    signal = parse_signal(typo)
    assert signal is not None
    result = validate_signal(signal)
    assert not result.is_valid
    assert any("Entry/SL distance too wide" in err for err in result.errors)
