from src.analytics.mt5_reconcile_helpers import _win_loss_label


def test_small_negative_reward_is_breakeven() -> None:
    assert _win_loss_label(-0.78) == "BREAKEVEN"


def test_tiny_positive_reward_is_breakeven() -> None:
    assert _win_loss_label(0.42) == "BREAKEVEN"


def test_clear_win_stays_win() -> None:
    assert _win_loss_label(17.25) == "WIN"


def test_clear_loss_stays_loss() -> None:
    assert _win_loss_label(-29.4) == "LOSS"
