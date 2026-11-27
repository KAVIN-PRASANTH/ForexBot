"""Trade row model mirroring the current Excel analytics payload."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

_DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%SZ",
    "%Y-%m-%dT%H:%M:%S.%fZ",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%d %H:%M:%S%z",
)


def _as_datetime(value: Any) -> Optional[datetime]:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1]
    for fmt in _DATETIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except Exception:
        return None


def _as_decimal(value: Any) -> Optional[Decimal]:
    if value in (None, ""):
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None


def _as_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_bool(value: Any) -> Optional[bool]:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes"}


import os

TABLE_NAME = (os.getenv("D1_TABLE_NAME") or "justmarket").strip()


class Trade(Base):
    """One analytics row per trade leg (writes to ``justmarket`` table)."""

    __tablename__ = TABLE_NAME
    __table_args__ = (
        Index(f"ix_{TABLE_NAME}_channel_name", "channel_name"),
        Index(f"ix_{TABLE_NAME}_trade_magic", "trade_magic"),
        Index(f"ix_{TABLE_NAME}_position_ticket", "position_ticket"),
        Index(f"ix_{TABLE_NAME}_order_ticket", "order_ticket"),
        Index(f"ix_{TABLE_NAME}_placed_at_utc", "placed_at_utc"),
        Index(f"ix_{TABLE_NAME}_status", "status"),
    )

    log_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    placed_at_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(), nullable=True)
    symbol: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    action: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    channel_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    risk_usd: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    reward_usd: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    lot_size: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    win_loss: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    closed_at_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(), nullable=True)
    trade_magic: Mapped[Optional[int]] = mapped_column(BigInteger(), nullable=True)
    position_ticket: Mapped[Optional[int]] = mapped_column(BigInteger(), nullable=True)
    order_ticket: Mapped[Optional[int]] = mapped_column(BigInteger(), nullable=True)
    send_ok: Mapped[Optional[bool]] = mapped_column(Boolean(), nullable=True)
    status: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    entry_target_price: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 6), nullable=True)
    last_updated_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(), nullable=True)

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Trade":
        """Build a model instance from the current row dict."""
        return cls(
            log_id=str(row.get("log_id") or "").strip(),
            placed_at_utc=_as_datetime(row.get("placed_at_ist") or row.get("placed_at_utc")),
            symbol=str(row.get("symbol") or "").strip() or None,
            action=str(row.get("action") or "").strip() or None,
            channel_name=str(row.get("channel_name") or "").strip() or None,
            risk_usd=_as_decimal(row.get("risk_usd")),
            reward_usd=_as_decimal(row.get("reward_usd")),
            lot_size=_as_decimal(row.get("lot_size")),
            win_loss=str(row.get("win_loss") or "").strip() or None,
            closed_at_utc=_as_datetime(row.get("closed_at_ist") or row.get("closed_at_utc")),
            trade_magic=_as_int(row.get("trade_magic")),
            position_ticket=_as_int(row.get("position_ticket")),
            order_ticket=_as_int(row.get("order_ticket")),
            send_ok=_as_bool(row.get("send_ok")),
            status=str(row.get("status") or "").strip() or None,
            entry_target_price=_as_decimal(row.get("entry_target_price")),
            last_updated_utc=_as_datetime(row.get("last_updated_ist") or row.get("last_updated_utc")),
        )

    def apply_updates(self, updates: dict[str, Any]) -> None:
        """Apply partial updates to the current ORM row."""
        if "placed_at_ist" in updates:
            self.placed_at_utc = _as_datetime(updates["placed_at_ist"])
        elif "placed_at_utc" in updates:
            self.placed_at_utc = _as_datetime(updates["placed_at_utc"])

        if "symbol" in updates:
            self.symbol = str(updates["symbol"] or "").strip() or None
        if "action" in updates:
            self.action = str(updates["action"] or "").strip() or None
        if "channel_name" in updates:
            self.channel_name = str(updates["channel_name"] or "").strip() or None
        if "risk_usd" in updates:
            self.risk_usd = _as_decimal(updates["risk_usd"])
        if "reward_usd" in updates:
            self.reward_usd = _as_decimal(updates["reward_usd"])
        if "lot_size" in updates:
            self.lot_size = _as_decimal(updates["lot_size"])
        if "win_loss" in updates:
            self.win_loss = str(updates["win_loss"] or "").strip() or None

        if "closed_at_ist" in updates:
            self.closed_at_utc = _as_datetime(updates["closed_at_ist"])
        elif "closed_at_utc" in updates:
            self.closed_at_utc = _as_datetime(updates["closed_at_utc"])

        if "trade_magic" in updates:
            self.trade_magic = _as_int(updates["trade_magic"])
        if "position_ticket" in updates:
            self.position_ticket = _as_int(updates["position_ticket"])
        if "order_ticket" in updates:
            self.order_ticket = _as_int(updates["order_ticket"])
        if "send_ok" in updates:
            self.send_ok = _as_bool(updates["send_ok"])
        if "status" in updates:
            self.status = str(updates["status"] or "").strip() or None
        if "entry_target_price" in updates:
            self.entry_target_price = _as_decimal(updates["entry_target_price"])

        if "last_updated_ist" in updates:
            self.last_updated_utc = _as_datetime(updates["last_updated_ist"])
        elif "last_updated_utc" in updates:
            self.last_updated_utc = _as_datetime(updates["last_updated_utc"])

        # Auto-heal win_loss if closed and reward is set
        if self.status == "CLOSED" and not self.win_loss and self.reward_usd is not None:
            self.win_loss = "WIN" if self.reward_usd > 0 else "LOSS"

    def as_row_dict(self) -> dict[str, Any]:
        """Serialize back into row dict formatted in IST."""

        def fmt_dt(value: Optional[datetime]) -> str:
            if value is None:
                return ""
            return value.strftime("%Y-%m-%d %H:%M:%S")

        p_str = fmt_dt(self.placed_at_utc)
        c_str = fmt_dt(self.closed_at_utc)
        u_str = fmt_dt(self.last_updated_utc)

        return {
            "log_id": self.log_id,
            "placed_at_utc": p_str,
            "placed_at_ist": p_str,
            "symbol": self.symbol or "",
            "action": self.action or "",
            "channel_name": self.channel_name or "",
            "risk_usd": str(self.risk_usd) if self.risk_usd is not None else "",
            "reward_usd": str(self.reward_usd) if self.reward_usd is not None else "",
            "lot_size": str(self.lot_size) if self.lot_size is not None else "",
            "win_loss": self.win_loss or "",
            "closed_at_utc": c_str,
            "closed_at_ist": c_str,
            "trade_magic": self.trade_magic if self.trade_magic is not None else "",
            "position_ticket": self.position_ticket if self.position_ticket is not None else "",
            "order_ticket": self.order_ticket if self.order_ticket is not None else "",
            "send_ok": self.send_ok if self.send_ok is not None else "",
            "status": self.status or "",
            "entry_target_price": (
                str(self.entry_target_price) if self.entry_target_price is not None else ""
            ),
            "last_updated_utc": u_str,
            "last_updated_ist": u_str,
        }
