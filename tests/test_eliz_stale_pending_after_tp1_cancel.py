"""Eliz: stale pending registry after TP1 pre-cancel must not block full format."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from src.parsers.eliz_pending import (
    clear_chat,
    find_eliz_full_update_target,
    pop_pending_by_magic_any_chat,
    register_pending,
)
from src.parsers.eliz_fx_academy import parse_full_signal

CHAT_ID = -1002340964636


def test_find_full_update_target_drops_stale_pending_when_mt5_trade_gone() -> None:
    clear_chat(CHAT_ID)
    register_pending(
        chat_id=CHAT_ID,
        symbol="GOLD.i#",
        action="BUY",
        entry=4336.0,
        trade_magic=8_000_651,
    )
    full = parse_full_signal("GOLD Buy 4335-4336 TP 4342 TP 4380 SL 4329")
    assert full is not None
    full["symbol"] = "GOLD.i#"

    with patch(
        "src.meta.trader.eliz_pending_still_live",
        return_value=(False, True),
    ):
        target = find_eliz_full_update_target(CHAT_ID, full)

    assert target is None
    assert (
        find_eliz_full_update_target(CHAT_ID, full) is None
    )


def test_pop_pending_by_magic_any_chat_removes_rows() -> None:
    clear_chat(CHAT_ID)
    register_pending(
        chat_id=CHAT_ID,
        symbol="GOLD.i#",
        action="BUY",
        entry=4336.0,
        trade_magic=8_000_651,
    )
    pop_pending_by_magic_any_chat(8_000_651)
    full = parse_full_signal("GOLD Buy 4335-4336 TP 4342 TP 4380 SL 4329")
    assert full is not None
    full["symbol"] = "GOLD.i#"
    assert find_eliz_full_update_target(CHAT_ID, full) is None


@pytest.mark.asyncio
async def test_full_format_falls_back_to_standalone_when_update_target_missing(
    monkeypatch,
) -> None:
    import importlib

    tg = importlib.import_module("src.telegram.client")

    clear_chat(CHAT_ID)
    register_pending(
        chat_id=CHAT_ID,
        symbol="GOLD.i#",
        action="BUY",
        entry=4336.0,
        trade_magic=8_000_651,
    )

    calls = {"standalone": 0, "update": 0}

    def fake_apply(*_args, **_kwargs):
        calls["update"] += 1
        return {"updated": 0, "failed": 0, "skipped": 0, "target_missing": True}

    def fake_execute(signal, notify, *, chat_id, is_eliz):
        calls["standalone"] += 1
        assert signal["sl"] == 4329.0
        assert signal["tp"] == [4342.0, 4380.0]

    class FakeFuture:
        def add_done_callback(self, _callback):
            return None

    class FakeExecutor:
        def submit(self, fn, *args, **kwargs):
            fn(*args, **kwargs)
            return FakeFuture()

    monkeypatch.setattr(tg, "processed_message_ids", tg._BoundedDedup())
    monkeypatch.setattr(tg, "resolve_broker_symbol", lambda symbol: "GOLD.i#")
    monkeypatch.setattr(
        "src.meta.trader.eliz_pending_still_live",
        lambda *_a, **_k: (True, True),
    )
    monkeypatch.setattr(tg, "apply_eliz_sl_tp", fake_apply)
    monkeypatch.setattr(tg, "_execute_approved_signal", fake_execute)
    monkeypatch.setattr(tg, "_TRADE_EXECUTOR", FakeExecutor())

    event = type(
        "E",
        (),
        {
            "chat_id": CHAT_ID,
            "chat": type(
                "C",
                (),
                {"username": None, "title": "Eliz FX Academy VIP", "id": CHAT_ID},
            )(),
            "message": type(
                "M",
                (),
                {"id": 42, "text": "GOLD Buy 4335-4336 TP 4342 TP 4380 SL 4329"},
            )(),
        },
    )()

    await tg._handle_eliz_message(
        event,
        ch="@eliz",
        cid=CHAT_ID,
        channel_name="Eliz FX Academy VIP",
        ch_line="Channel: Eliz",
        message="GOLD Buy 4335-4336 TP 4342 TP 4380 SL 4329",
    )

    assert calls["update"] == 1
    assert calls["standalone"] == 1
