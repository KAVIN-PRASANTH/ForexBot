"""Breakeven must update every open leg for the signal magic, not only ticket-matched legs."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import MetaTrader5 as mt5

from src.meta.trader import move_sl_to_breakeven_for_signal


def _sell_pos(ticket: int, magic: int = 8000001) -> MagicMock:
    p = MagicMock()
    p.ticket = ticket
    p.magic = magic
    p.symbol = "XAUUSD.s"
    p.type = 1  # SELL
    p.price_open = 4498.88
    p.sl = 4508.94
    p.tp = 4456.0
    return p


@patch("src.meta.trader._order_send_with_retry")
@patch("src.meta.trader._mt5_symbol_info")
@patch("src.meta.trader._ensure_mt5_connection", return_value=True)
@patch("src.meta.trader._mt5_positions_get")
def test_be_updates_all_magic_positions_when_ticket_list_partial(
    mock_positions_get,
    _mock_conn,
    mock_symbol_info,
    mock_send,
) -> None:
    leg1 = _sell_pos(367251)
    leg2 = _sell_pos(367252)
    mock_positions_get.return_value = [leg1, leg2]

    info = MagicMock()
    info.point = 0.01
    info.digits = 2
    mock_symbol_info.return_value = info

    ok_result = MagicMock(retcode=mt5.TRADE_RETCODE_DONE, comment="ok")
    mock_send.return_value = (ok_result, None, 1)

    # Only leg1 position ticket recorded — simulates order-ticket mismatch at place time.
    move_sl_to_breakeven_for_signal(
        "XAUUSD.s",
        8000001,
        [367251],
        notify=None,
    )

    assert mock_send.call_count == 2
