"""Eliz alert: TP1 monitor on single-line signals without explicit LIMIT."""
from __future__ import annotations

from src.meta.trader import _resolve_tp1_monitor_level


def test_eliz_alert_uses_temp_tp_for_monitor() -> None:
    signal = {
        "source": "ELIZFXACADEMY",
        "eliz_awaiting_levels": True,
        "tp": [4461.0],
    }
    assert _resolve_tp1_monitor_level(signal, multi_legs=False, tps=[4461.0]) == 4461.0


def test_eliz_explicit_limit_alert_waits_for_full_format() -> None:
    signal = {
        "source": "ELIZFXACADEMY",
        "eliz_awaiting_levels": True,
        "eliz_explicit_limit": True,
        "tp": [4461.0],
    }
    assert _resolve_tp1_monitor_level(signal, multi_legs=False, tps=[4461.0]) is None


def test_eliz_full_signal_uses_first_tp() -> None:
    signal = {
        "source": "ELIZFXACADEMY",
        "eliz_phase": "full",
        "tp": [4459.0, 4500.0],
    }
    assert _resolve_tp1_monitor_level(signal, multi_legs=False, tps=[4459.0, 4500.0]) == 4459.0
