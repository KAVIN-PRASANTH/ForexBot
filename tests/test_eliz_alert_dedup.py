"""Eliz: skip duplicate alert lines for the same entry intent."""
from __future__ import annotations

import pytest

from src.parsers.eliz_fx_academy import classify_eliz_message
from src.parsers.eliz_pending import (
    clear_chat,
    find_overlapping_pending_alert,
    register_pending,
)


CHAT_ID = -1002340964636


def test_buying_area_then_gold_buy_single_line_is_duplicate_alert() -> None:
    clear_chat(CHAT_ID)
    first = classify_eliz_message("Gold Buying area 4464-4465\nSL 4458")
    second = classify_eliz_message("GOLD Buy 4465")
    assert first and first["kind"] == "alert"
    assert second and second["kind"] == "alert"

    register_pending(
        chat_id=CHAT_ID,
        symbol=str(first["symbol"]),
        action="BUY",
        entry=float(first["entry"]),
        trade_magic=8_111_111,
    )

    overlap = find_overlapping_pending_alert(CHAT_ID, second)
    assert overlap is not None
    assert overlap.trade_magic == 8_111_111
    assert overlap.entry == 4465.0


def test_register_pending_keeps_first_magic_for_same_key() -> None:
    clear_chat(CHAT_ID)
    first = register_pending(
        chat_id=CHAT_ID,
        symbol="GOLD",
        action="BUY",
        entry=4465.0,
        trade_magic=8_111_111,
    )
    second = register_pending(
        chat_id=CHAT_ID,
        symbol="GOLD",
        action="BUY",
        entry=4465.0,
        trade_magic=8_222_222,
    )
    assert second.trade_magic == 8_111_111
    assert first is second


@pytest.mark.asyncio
async def test_eliz_second_alert_line_skips_trade_pipeline(monkeypatch) -> None:
    import importlib

    tg = importlib.import_module("src.telegram.client")

    clear_chat(CHAT_ID)
    register_pending(
        chat_id=CHAT_ID,
        symbol="XAUUSD",
        action="BUY",
        entry=4465.0,
        trade_magic=8_111_111,
    )

    pipeline_calls = {"n": 0}

    async def fake_pipeline(*_args, **_kwargs):
        pipeline_calls["n"] += 1

    monkeypatch.setattr(tg, "processed_message_ids", tg._BoundedDedup())
    monkeypatch.setattr(tg, "_run_trade_pipeline", fake_pipeline)
    monkeypatch.setattr(tg, "resolve_broker_symbol", lambda symbol: "GOLD.i#")
    monkeypatch.setattr(tg, "find_eliz_trade_magic_in_entry_range", lambda *a, **k: None)

    event = type(
        "E",
        (),
        {
            "chat_id": CHAT_ID,
            "chat": type("C", (), {"username": None, "title": "Eliz FX Academy VIP", "id": CHAT_ID})(),
            "message": type("M", (), {"id": 99, "text": "GOLD Buy 4465"})(),
        },
    )()

    await tg._handle_eliz_message(
        event,
        ch="@eliz",
        cid=CHAT_ID,
        channel_name="Eliz FX Academy VIP",
        ch_line="Channel: Eliz",
        message="GOLD Buy 4465",
    )

    assert pipeline_calls["n"] == 0
