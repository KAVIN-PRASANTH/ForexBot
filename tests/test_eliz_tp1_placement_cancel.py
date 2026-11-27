"""Eliz: cancel pending LIMIT when TP1 is already reached at signal time."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from src.meta import trader as tr


def test_cancel_eliz_pending_when_tp1_already_reached_at_placement() -> None:
    signal = {
        "source": "ELIZFXACADEMY",
        "tp": [4510.0],
        "order_type": "LIMIT",
    }
    tick = SimpleNamespace(bid=4511.0, ask=4511.0)
    cancelled = {"n": 0}

    with patch.object(tr, "_has_pending_for_magic", return_value=True), patch.object(
        tr, "_tp1_price_touching", return_value=True
    ), patch.object(
        tr,
        "cancel_pending_orders_for_signal",
        lambda *args, **kwargs: cancelled.__setitem__("n", 1) or 1,
    ):
        removed = tr._cancel_eliz_pending_if_tp1_already_reached(
            signal,
            "GOLD.i#",
            "BUY",
            42,
            tick,
            None,
            context="test",
        )

    assert removed == 1
    assert cancelled["n"] == 1


def test_skip_cancel_when_market_or_tp1_not_touched() -> None:
    signal = {"source": "ELIZFXACADEMY", "tp": [4510.0], "order_type": "MARKET"}
    tick = SimpleNamespace(bid=4500.0, ask=4500.0)

    with patch.object(tr, "cancel_pending_orders_for_signal") as mock_cancel:
        tr._cancel_eliz_pending_if_tp1_already_reached(
            signal, "GOLD.i#", "BUY", 42, tick, None, context="test"
        )
        mock_cancel.assert_not_called()

    signal["order_type"] = "LIMIT"
    with patch.object(tr, "_has_pending_for_magic", return_value=True), patch.object(
        tr, "_tp1_price_touching", return_value=False
    ), patch.object(tr, "cancel_pending_orders_for_signal") as mock_cancel:
        tr._cancel_eliz_pending_if_tp1_already_reached(
            signal, "GOLD.i#", "BUY", 42, tick, None, context="test"
        )
        mock_cancel.assert_not_called()
