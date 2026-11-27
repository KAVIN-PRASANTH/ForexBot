"""Service helpers for ingesting bot-side trade state into Cloudflare D1."""
from __future__ import annotations

from typing import Any, Iterable

from app.repositories import D1TradeRepository


class TradeIngestService:
    """Thin orchestration layer over the Cloudflare D1 trade repository."""

    def __init__(self, repository: D1TradeRepository):
        self.repository = repository

    def ingest_snapshot(self, row: dict[str, Any]) -> None:
        """Insert or merge one trade analytics row."""
        self.repository.upsert_trade_row(row)

    def apply_trade_updates(self, log_id: str, updates: dict[str, Any]) -> None:
        """Persist a bot-side status / PnL / ticket update."""
        self.repository.update_trade_row(log_id, updates)

    def mark_tp1_managed(self, log_ids: Iterable[str]) -> int:
        """Persist the post-TP1 management status used by the live bot."""
        return self.repository.mark_tp1_post_management(log_ids)
