import importlib
from types import SimpleNamespace

import pytest

from src.parsers.eliz_pending import (
    clear_chat,
    find_eliz_full_update_target,
    find_matching_pending,
    register_pending,
)
from src.parsers.eliz_fx_academy import parse_alert_line, parse_full_signal
from src.risk_management.entry_validator import EntryZoneResult, OrderType

tg = importlib.import_module("src.telegram.client")


CHAT_ID = -1002340964636


def _event(message: str, message_id: int = 1):
    return SimpleNamespace(
        chat_id=CHAT_ID,
        chat=SimpleNamespace(username="collectivesignals9626", title=None, id=CHAT_ID),
        message=SimpleNamespace(id=message_id, text=message),
    )


def _reset_dedup(monkeypatch) -> None:
    monkeypatch.setattr(tg, "processed_message_ids", tg._BoundedDedup())
    monkeypatch.setattr(tg, "processed_signal_fingerprints", tg._TimedDedup())


@pytest.mark.asyncio
async def test_eliz_alert_pipeline_submits_place_trade_and_registers_pending(monkeypatch) -> None:
    _reset_dedup(monkeypatch)
    clear_chat(CHAT_ID)
    submissions = []
    messages = []
    parsed = parse_alert_line("GOLD BUY 4474")
    parsed["symbol"] = "GOLD.i#"
    parsed["trade_group_magic"] = 8_654_321
    parsed["channel_name"] = "collectivesignals9626"
    parsed["telegram_chat_id"] = str(CHAT_ID)
    parsed["telegram_message_id"] = 10

    class FakeFuture:
        def add_done_callback(self, _callback):
            return None

    class FakeExecutor:
        def submit(self, fn, *args, **kwargs):
            submissions.append((fn, args, kwargs))
            return FakeFuture()

    async def fake_send_message(message):
        messages.append(message)

    monkeypatch.setattr(tg, "send_message", fake_send_message)
    monkeypatch.setattr(tg, "_TRADE_EXECUTOR", FakeExecutor())
    monkeypatch.setattr(tg, "main_loop", object())
    monkeypatch.setattr(tg, "estimate_actual_risk", lambda signal, lot_size: 0.0)
    monkeypatch.setattr(
        tg,
        "validate_entry_zone",
        lambda signal: EntryZoneResult(
            is_valid=True,
            order_type=OrderType.MARKET,
            entry_price=4474.5,
            current_price=4474.5,
            price_status="IN_ZONE",
            message="ok",
            reason="ok",
        ),
    )

    await tg._run_trade_pipeline(
        _event("GOLD BUY 4474", message_id=10),
        ch="@collectivesignals9626",
        cid=CHAT_ID,
        channel_name="collectivesignals9626",
        ch_line="Channel: @collectivesignals9626",
        message="GOLD BUY 4474",
        parsed=parsed,
        trade_magic=8_654_321,
    )

    assert submissions
    assert submissions[0][0] is tg._execute_approved_signal
    submitted_signal = submissions[0][1][0]
    assert submitted_signal["lot_size"] == 0.10
    assert submitted_signal["order_type"] == "MARKET"
    full = parse_full_signal("GOLD BUY 4474-4475 TP 4482 TP 4490 SL 4466")
    full["symbol"] = "GOLD.i#"
    pending = find_matching_pending(CHAT_ID, full)
    assert pending is not None
    assert pending.trade_magic == 8_654_321
    assert messages


@pytest.mark.asyncio
async def test_eliz_single_line_alert_submits_trade_pipeline(monkeypatch) -> None:
    clear_chat(CHAT_ID)
    _reset_dedup(monkeypatch)
    captured = {}

    monkeypatch.setattr(tg, "resolve_broker_symbol", lambda symbol: "GOLD.i#")

    async def fake_pipeline(*_args, **kwargs):
        captured["parsed"] = kwargs["parsed"]

    monkeypatch.setattr(tg, "_run_trade_pipeline", fake_pipeline)

    await tg._handle_eliz_message(
        _event("GOLD BUY 4474"),
        ch="@collectivesignals9626",
        cid=CHAT_ID,
        channel_name="collectivesignals9626",
        ch_line="Channel: @collectivesignals9626",
        message="GOLD BUY 4474",
    )

    parsed = captured["parsed"]
    assert parsed["symbol"] == "GOLD.i#"
    assert parsed["action"] == "BUY"
    assert parsed["entry"] == 4474.0
    assert parsed["entry_min"] == 4474.0
    assert parsed["entry_max"] == 4474.0
    assert parsed["entry_check_min"] == 4474.0
    assert parsed["entry_check_max"] == 4475.0
    assert parsed["sl"] == 4466.0
    assert parsed["tp"] == [4482.0, 4490.0]
    assert parsed["eliz_awaiting_levels"] is True
    assert parsed["lot_size"] == 0.10


@pytest.mark.asyncio
async def test_eliz_full_after_alert_updates_existing_trade(monkeypatch) -> None:
    _reset_dedup(monkeypatch)
    clear_chat(CHAT_ID)
    register_pending(
        chat_id=CHAT_ID,
        symbol="GOLD.i#",
        action="BUY",
        entry=4475.0,
        trade_magic=8_123_456,
    )
    calls = {}

    monkeypatch.setattr(tg, "resolve_broker_symbol", lambda symbol: "GOLD.i#")

    def fake_apply(magic, *, symbol, action, sl, tp, notify):
        calls["update"] = {
            "magic": magic,
            "symbol": symbol,
            "action": action,
            "sl": sl,
            "tp": tp,
        }
        return {"updated": 1, "failed": 0, "skipped": 0}

    class FakeFuture:
        def __init__(self, result):
            self._result = result

        def result(self):
            return self._result

        def add_done_callback(self, callback):
            callback(self)

    class FakeExecutor:
        def submit(self, fn, *args, **kwargs):
            return FakeFuture(fn(*args, **kwargs))

    monkeypatch.setattr(
        "src.meta.trader.eliz_pending_still_live",
        lambda *_a, **_k: (True, True),
    )
    monkeypatch.setattr(tg, "apply_eliz_sl_tp", fake_apply)
    monkeypatch.setattr(tg, "_TRADE_EXECUTOR", FakeExecutor())

    await tg._handle_eliz_message(
        _event("GOLD BUY 4474-4475 TP 4481 TP 4510 SL 4468", message_id=2),
        ch="@collectivesignals9626",
        cid=CHAT_ID,
        channel_name="collectivesignals9626",
        ch_line="Channel: @collectivesignals9626",
        message="GOLD BUY 4474-4475 TP 4481 TP 4510 SL 4468",
    )

    assert calls["update"] == {
        "magic": 8_123_456,
        "symbol": "GOLD.i#",
        "action": "BUY",
        "sl": 4468.0,
        "tp": [4481.0, 4510.0],
    }


@pytest.mark.asyncio
async def test_eliz_full_after_alert_rejects_update_when_sl_distance_exceeds_ten_points(monkeypatch) -> None:
    _reset_dedup(monkeypatch)
    clear_chat(CHAT_ID)
    register_pending(
        chat_id=CHAT_ID,
        symbol="GOLD.i#",
        action="BUY",
        entry=4475.0,
        trade_magic=8_123_456,
    )

    calls = {"apply_called": False}
    messages = []

    monkeypatch.setattr(tg, "resolve_broker_symbol", lambda symbol: "GOLD.i#")

    def fake_apply(*_args, **_kwargs):
        calls["apply_called"] = True
        return {"updated": 0, "failed": 0, "skipped": 0}

    async def fake_send_message(message):
        messages.append(message)

    monkeypatch.setattr(
        "src.meta.trader.eliz_pending_still_live",
        lambda *_a, **_k: (True, True),
    )
    monkeypatch.setattr(tg, "apply_eliz_sl_tp", fake_apply)
    monkeypatch.setattr(tg, "send_message", fake_send_message)

    await tg._handle_eliz_message(
        _event("GOLD BUY 4474-4475 TP 4481 TP 4510 SL 4463", message_id=22),
        ch="@collectivesignals9626",
        cid=CHAT_ID,
        channel_name="collectivesignals9626",
        ch_line="Channel: @collectivesignals9626",
        message="GOLD BUY 4474-4475 TP 4481 TP 4510 SL 4463",
    )

    assert calls["apply_called"] is False
    assert any("ELIZ SL UPDATE REJECTED" in msg for msg in messages)


@pytest.mark.asyncio
async def test_eliz_full_without_pending_submits_standalone_trade(monkeypatch) -> None:
    _reset_dedup(monkeypatch)
    clear_chat(CHAT_ID)
    captured = {}

    monkeypatch.setattr(tg, "resolve_broker_symbol", lambda symbol: "GOLD.i#")

    async def fake_pipeline(*_args, **kwargs):
        captured["parsed"] = kwargs["parsed"]

    monkeypatch.setattr(tg, "_run_trade_pipeline", fake_pipeline)

    await tg._handle_eliz_message(
        _event("GOLD BUY 4474-4475 TP 4481 TP 4510 SL 4468", message_id=3),
        ch="@collectivesignals9626",
        cid=CHAT_ID,
        channel_name="collectivesignals9626",
        ch_line="Channel: @collectivesignals9626",
        message="GOLD BUY 4474-4475 TP 4481 TP 4510 SL 4468",
    )

    parsed = captured["parsed"]
    assert parsed["symbol"] == "GOLD.i#"
    assert parsed["action"] == "BUY"
    assert parsed["entry"] == 4475.0
    assert parsed["sl"] == 4468.0
    assert parsed["tp"] == [4481.0, 4510.0]
    assert parsed["eliz_phase"] == "full_standalone"
    assert "eliz_tp2_unfilled_cancel" not in parsed


@pytest.mark.asyncio
async def test_eliz_duplicate_fingerprint_not_applied(monkeypatch) -> None:
    _reset_dedup(monkeypatch)
    clear_chat(CHAT_ID)
    submissions = []

    class FakeFuture:
        def add_done_callback(self, _callback):
            return None

    class FakeExecutor:
        def submit(self, fn, *args, **kwargs):
            submissions.append((fn, args, kwargs))
            return FakeFuture()

    async def fake_send_message(_message):
        return None

    monkeypatch.setattr(tg, "send_message", fake_send_message)
    monkeypatch.setattr(tg, "_TRADE_EXECUTOR", FakeExecutor())
    monkeypatch.setattr(tg, "main_loop", object())
    monkeypatch.setattr(tg, "estimate_actual_risk", lambda signal, lot_size: 0.0)
    monkeypatch.setattr(
        tg,
        "validate_entry_zone",
        lambda signal: EntryZoneResult(
            is_valid=True,
            order_type=OrderType.MARKET,
            entry_price=4474.5,
            current_price=4474.5,
            price_status="IN_ZONE",
            message="ok",
            reason="ok",
        ),
    )

    parsed = parse_alert_line("GOLD BUY 4474")
    parsed["symbol"] = "GOLD.i#"
    parsed["trade_group_magic"] = 1
    parsed["channel_name"] = "collectivesignals9626"
    parsed["telegram_chat_id"] = str(CHAT_ID)
    parsed["telegram_message_id"] = 10

    event = _event("GOLD BUY 4474", message_id=10)
    for _ in range(2):
        await tg._run_trade_pipeline(
            event,
            ch="@collectivesignals9626",
            cid=CHAT_ID,
            channel_name="collectivesignals9626",
            ch_line="Channel: @collectivesignals9626",
            message="GOLD BUY 4474",
            parsed=dict(parsed),
            trade_magic=1,
        )

    assert len(submissions) == 2
