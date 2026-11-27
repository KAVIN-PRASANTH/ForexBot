"""Tests for My Billion TP monitor levels (cancel pendings at Target 2)."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

from src.meta.trader import _tp_levels_for_monitor, monitor_tp1


def test_my_billion_tp_levels_use_target2_for_pending_cancel() -> None:
    signal = {
        "source": "MYBILLIONFOREX",
        "tp": [4486.0, 4482.0, 4476.0],
    }
    tp_be, tp_cancel = _tp_levels_for_monitor(signal)
    assert tp_be == 4486.0
    assert tp_cancel == 4482.0


@patch("src.meta.trader._wait_for_mt5_connection")
@patch("src.meta.trader._mt5_symbol_info_tick")
@patch("src.meta.trader._mt5_positions_get", return_value=[])
@patch("src.meta.trader._mt5_orders_get")
@patch("src.meta.trader.cancel_pending_orders_for_signal")
def test_my_billion_does_not_cancel_on_target1_before_fill(
    mock_cancel,
    mock_orders_get,
    _mock_positions_get,
    mock_tick,
    _mock_conn,
) -> None:
    """Target 1 touch while waiting for fill must not remove My Billion pendings."""
    order1 = MagicMock(magic=99999)
    order2 = MagicMock(magic=99999)
    mock_orders_get.return_value = [order1, order2]

    tick = MagicMock(bid=4485.0, ask=4485.0, last=4485.0)
    mock_tick.return_value = tick

    call_count = {"n": 0}

    def tick_side_effect(*_args, **_kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return tick
        raise KeyboardInterrupt

    mock_tick.side_effect = tick_side_effect

    try:
        monitor_tp1(
            "XAUUSD.s",
            4486.0,
            "SELL",
            None,
            99999,
            [],
            wait_for_first_position=True,
            cancel_pending_tp=4482.0,
        )
    except KeyboardInterrupt:
        pass

    mock_cancel.assert_not_called()


@patch("src.meta.trader._wait_for_mt5_connection")
@patch("src.meta.trader._mt5_symbol_info_tick", return_value=None)
@patch("src.meta.trader._mt5_positions_get")
@patch("src.meta.trader.cancel_pending_orders_for_signal")
def test_monitor_tp1_exits_when_no_tick_and_all_positions_closed(
    mock_cancel,
    mock_pos_get,
    _mock_tick,
    _mock_conn,
) -> None:
    """When ticks fail repeatedly and positions are closed, monitor_tp1 must stop cleanly."""
    pos1 = MagicMock(magic=12345, volume=0.05)
    # First baseline returns pos1, then loop returns empty positions
    mock_pos_get.side_effect = [[pos1], [], [], [], [], [], []]

    monitor_tp1(
        "GOLD.i#",
        4015.0,
        "SELL",
        None,
        12345,
        [],
        wait_for_first_position=False,
    )

    mock_cancel.assert_called_once()
