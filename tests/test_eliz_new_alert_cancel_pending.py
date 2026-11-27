"""Cancel stale unfilled limits when a new signal arrives (all monitored channels)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.meta import trader as tr
from src.parsers.eliz_pending import (
    clear_chat,
    find_overlapping_pending_alert,
    pop_pending_by_magic,
    register_pending,
)

CHAT_ID = -1002340964636


OLD_MAGIC = 8_001_111
OTHER_SIDE_MAGIC = 8_002_222


def _order(magic: int, side: str = "BUY", price: float = 4453.0) -> SimpleNamespace:
    order_type = 2 if side == "BUY" else 3
    return SimpleNamespace(
        magic=magic,
        type=order_type,
        price_open=price,
        ticket=magic * 10,
        time_setup=magic,
    )


def test_cancel_unfilled_eliz_pending_for_new_alert() -> None:
    orders = [
        _order(OLD_MAGIC),
        _order(OTHER_SIDE_MAGIC, side="SELL", price=4500.0),
    ]

    with patch.object(tr, "_ensure_mt5_connection", return_value=True), patch.object(
        tr, "_mt5_symbol_select", return_value=True
    ), patch.object(tr, "_mt5_orders_get", return_value=orders), patch.object(
        tr, "_has_position_for_magic", return_value=False
    ), patch.object(
        tr, "cancel_pending_orders_for_signal", side_effect=[1, 0]
    ) as mock_cancel:
        cancelled = tr.cancel_unfilled_pendings_for_new_signal(
            "GOLD.i#", "BUY", "ELIZFXACADEMY", notify=None
        )

    assert cancelled == [OLD_MAGIC]
    mock_cancel.assert_called_once_with("GOLD.i#", OLD_MAGIC, None)


def test_cancel_only_matches_same_source_magic_range() -> None:
    top_magic = 6_001_111
    eliz_magic = 8_001_111
    orders = [_order(top_magic, side="SELL"), _order(eliz_magic)]

    with patch.object(tr, "_ensure_mt5_connection", return_value=True), patch.object(
        tr, "_mt5_symbol_select", return_value=True
    ), patch.object(tr, "_mt5_orders_get", return_value=orders), patch.object(
        tr, "_has_position_for_magic", return_value=False
    ), patch.object(tr, "cancel_pending_orders_for_signal", return_value=1) as mock_cancel:
        cancelled = tr.cancel_unfilled_pendings_for_new_signal(
            "AUDNZD", "SELL", "TOPTRADINGSIGNALS", notify=None
        )

    assert cancelled == [top_magic]
    mock_cancel.assert_called_once_with("AUDNZD", top_magic, None)


def test_skip_cancel_when_eliz_magic_has_open_position() -> None:
    orders = [_order(OLD_MAGIC)]

    with patch.object(tr, "_ensure_mt5_connection", return_value=True), patch.object(
        tr, "_mt5_symbol_select", return_value=True
    ), patch.object(tr, "_mt5_orders_get", return_value=orders), patch.object(
        tr, "_has_position_for_magic", return_value=True
    ), patch.object(tr, "cancel_pending_orders_for_signal") as mock_cancel:
        cancelled = tr.cancel_unfilled_pendings_for_new_signal(
            "GOLD.i#", "BUY", "ELIZFXACADEMY", notify=None
        )

    assert cancelled == []
    mock_cancel.assert_not_called()


def test_pop_pending_by_magic_clears_registry() -> None:
    clear_chat(CHAT_ID)
    register_pending(
        chat_id=CHAT_ID,
        symbol="XAUUSD",
        action="BUY",
        entry=4453.0,
        trade_magic=OLD_MAGIC,
    )
    pop_pending_by_magic(CHAT_ID, OLD_MAGIC)
    assert (
        find_overlapping_pending_alert(
            CHAT_ID,
            {"symbol": "XAUUSD", "action": "BUY", "entry": 4453.0},
        )
        is None
    )


@pytest.mark.asyncio
async def test_new_eliz_alert_runs_pipeline_when_old_pending_exists(monkeypatch) -> None:
    import importlib

    tg = importlib.import_module("src.telegram.client")

    clear_chat(CHAT_ID)
    pipeline_calls = {"n": 0}

    async def fake_pipeline(*_args, **_kwargs):
        pipeline_calls["n"] += 1

    monkeypatch.setattr(tg, "processed_message_ids", tg._BoundedDedup())
    monkeypatch.setattr(tg, "_run_trade_pipeline", fake_pipeline)
    monkeypatch.setattr(tg, "resolve_broker_symbol", lambda symbol: "GOLD.i#")

    event = type(
        "E",
        (),
        {
            "chat_id": CHAT_ID,
            "chat": type(
                "C",
                (),
                {
                    "username": None,
                    "title": "Eliz FX Academy VIP",
                    "id": CHAT_ID,
                },
            )(),
            "message": type("M", (), {"id": 101, "text": "GOLD BUY LIMIT 4470"})(),
        },
    )()

    await tg._handle_eliz_message(
        event,
        ch="@eliz",
        cid=CHAT_ID,
        channel_name="Eliz FX Academy VIP",
        ch_line="Channel: Eliz",
        message="GOLD BUY LIMIT 4470",
    )

    assert pipeline_calls["n"] == 1
