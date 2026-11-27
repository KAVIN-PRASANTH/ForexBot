from pathlib import Path

import src.signal_notebook as nb
from src.signal_notebook import (
    append_not_placed_signal,
    append_signal_record,
    format_signal_block,
    notebook_path,
    signal_format_label,
)


def test_append_creates_day_header_and_entry(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(nb, "project_root", lambda: tmp_path)
    rel = Path("notebook.txt")
    parsed = {
        "action": "BUY",
        "symbol": "GOLD",
        "entry_quote_first": 4452.0,
        "entry_quote_second": 4453.0,
        "sl": 4446.0,
        "tp": [4459.0, 4500.0],
        "eliz_phase": "full",
    }

    append_not_placed_signal(
        channel_name="eliz_test",
        reason="validation",
        detail="SL too far from entry",
        parsed=parsed,
        raw_message="GOLD BUY 4452-4453\nTP 4459\nTP 4500\nSL 4446",
        rel_path=rel,
    )

    path = notebook_path(rel)
    text = path.read_text(encoding="utf-8")
    assert "NOT PLACED" in text
    assert "full" in text
    assert "validation" in text
    assert "GOLD BUY 4452-4453" in text
    assert "Signal validation failed" in text
    assert "SL too far from entry" in text
    assert any(day in text for day in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"))

    append_not_placed_signal(
        channel_name="eliz_test",
        reason="entry",
        detail="Price below zone",
        parsed=parsed,
        rel_path=rel,
    )
    text2 = path.read_text(encoding="utf-8")
    assert text2.count("NOT PLACED") == 2
    assert sum(text2.count(f"{d},") for d in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")) == 1


def test_append_executed_signal(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(nb, "project_root", lambda: tmp_path)
    rel = Path("notebook.txt")
    parsed = {
        "action": "SELL",
        "symbol": "GOLD.i#",
        "entry": 4492.0,
        "sl": 4496.0,
        "tp": [4488.0, 4484.0, 4480.0],
    }

    append_signal_record(
        channel_name="MY BILLION FX PREMIUM",
        executed=True,
        reason="executed",
        detail="MT5 accepted order(s) for GOLD.i# SELL",
        parsed=parsed,
        raw_message="#XAUUSD | Sell 4492.00 ...",
        mt5_tickets=[1001, 1002, 1003],
        rel_path=rel,
    )

    text = notebook_path(rel).read_text(encoding="utf-8")
    assert "EXECUTED" in text
    assert "full" in text
    assert "Executed in MT5" in text
    assert "1001, 1002, 1003" in text


def test_format_signal_block_from_parsed() -> None:
    block = format_signal_block(
        {
            "action": "BUY",
            "symbol": "GOLD.i#",
            "entry": 4453.0,
            "entry_min": 4453.0,
            "entry_max": 4453.0,
            "sl": 4446.0,
            "tp": [4459.0],
        }
    )
    assert "GOLD.i# BUY" in block
    assert "SL 4446.0" in block
    assert "TP 4459.0" in block


def test_signal_format_label() -> None:
    assert signal_format_label({"eliz_phase": "alert", "eliz_awaiting_levels": True}) == "single (alert)"
    assert signal_format_label({"eliz_phase": "full"}) == "full"
    assert signal_format_label({"action": "SELL", "symbol": "XAUUSD"}) == "full"
