"""Repository layer for Cloudflare D1 persistence and query access."""
from __future__ import annotations

from app.repositories.d1_trade_repository import D1TradeRepository

__all__ = ["D1TradeRepository", "get_default_repository"]


def get_default_repository() -> D1TradeRepository:
    """Return the Cloudflare D1 repository instance."""
    return D1TradeRepository()
