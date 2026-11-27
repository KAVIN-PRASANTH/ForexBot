"""Cloudflare D1 repository mirroring the TradeRepository interface with IST support."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from app.config import get_settings
from app.db.models import Trade

_TERMINAL_STATUSES = {"FAILED_SEND", "CLOSED", "REMOVED", "EXPIRED", "REJECTED"}

# Indian Standard Time (UTC+5:30)
IST = timezone(timedelta(hours=5, minutes=30))

_COLS = [
    "log_id",
    "placed_at_utc",
    "placed_at_ist",
    "symbol",
    "action",
    "channel_name",
    "risk_usd",
    "reward_usd",
    "lot_size",
    "win_loss",
    "closed_at_utc",
    "closed_at_ist",
    "trade_magic",
    "position_ticket",
    "order_ticket",
    "send_ok",
    "status",
    "entry_target_price",
    "last_updated_utc",
    "last_updated_ist",
]


def _ist_now_str() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


class D1TradeRepository:
    """Repository over Cloudflare D1 trade table (default: justmarket)."""

    def __init__(
        self,
        account_id: Optional[str] = None,
        database_id: Optional[str] = None,
        api_token: Optional[str] = None,
        table_name: Optional[str] = None,
    ):
        settings = get_settings()
        self.account_id = account_id or settings.cf_account_id or os.getenv("CF_ACCOUNT_ID")
        self.database_id = database_id or settings.cf_database_id or os.getenv("CF_DATABASE_ID")
        self.api_token = api_token or settings.cf_api_token or os.getenv("CF_API_TOKEN")
        self.table_name = (
            table_name
            or os.getenv("D1_TABLE_NAME")
            or getattr(settings, "d1_table_name", None)
            or "justmarket"
        ).strip()

        if not self.account_id or not self.database_id or not self.api_token:
            raise ValueError(
                "Cloudflare D1 configuration missing. Please ensure CF_ACCOUNT_ID, "
                "CF_DATABASE_ID, and CF_API_TOKEN are set in .env."
            )

        self.endpoint = (
            f"https://api.cloudflare.com/client/v4/accounts/{self.account_id}/"
            f"d1/database/{self.database_id}/query"
        )

    def _execute(self, sql: str, params: Optional[list[Any]] = None) -> list[dict[str, Any]]:
        payload = json.dumps({"sql": sql, "params": params or []}).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_token}",
            "Content-Type": "application/json",
        }
        req = urllib.request.Request(self.endpoint, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if not data.get("success"):
                    raise RuntimeError(f"Cloudflare D1 error: {data.get('errors')}")
                result = data.get("result", [{}])[0]
                return result.get("results", [])
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Cloudflare HTTP {exc.code}: {err_body}") from exc

    def get_by_log_id(self, log_id: str) -> Optional[Trade]:
        if not log_id:
            return None
        rows = self._execute(f"SELECT * FROM {self.table_name} WHERE log_id = ? LIMIT 1;", [str(log_id).strip()])
        if not rows:
            return None
        return Trade.from_row(rows[0])

    def upsert_trade_row(self, row: dict[str, Any]) -> Trade:
        payload = dict(row)
        log_id = str(payload.get("log_id") or "").strip()
        if not log_id:
            raise ValueError("log_id is required")

        # Default timestamp to IST if missing
        now_ist = _ist_now_str()
        if not payload.get("placed_at_ist") and not payload.get("placed_at_utc"):
            payload["placed_at_ist"] = now_ist
            payload["placed_at_utc"] = now_ist
        if not payload.get("last_updated_ist") and not payload.get("last_updated_utc"):
            payload["last_updated_ist"] = now_ist
            payload["last_updated_utc"] = now_ist

        trade = Trade.from_row(payload)
        row_dict = trade.as_row_dict()

        params: list[Any] = []
        for c in _COLS:
            val = row_dict.get(c)
            if c == "send_ok" and val is not None:
                val = 1 if val is True or str(val).lower() in ("true", "1") else 0
            elif val == "":
                val = None
            params.append(val)

        sql = f"""
        INSERT INTO {self.table_name} ({", ".join(_COLS)})
        VALUES ({", ".join(["?"] * len(_COLS))})
        ON CONFLICT(log_id) DO UPDATE SET
            placed_at_utc = excluded.placed_at_utc,
            placed_at_ist = excluded.placed_at_ist,
            symbol = excluded.symbol,
            action = excluded.action,
            channel_name = excluded.channel_name,
            risk_usd = excluded.risk_usd,
            reward_usd = excluded.reward_usd,
            lot_size = excluded.lot_size,
            win_loss = excluded.win_loss,
            closed_at_utc = excluded.closed_at_utc,
            closed_at_ist = excluded.closed_at_ist,
            trade_magic = excluded.trade_magic,
            position_ticket = excluded.position_ticket,
            order_ticket = excluded.order_ticket,
            send_ok = excluded.send_ok,
            status = excluded.status,
            entry_target_price = excluded.entry_target_price,
            last_updated_utc = excluded.last_updated_utc,
            last_updated_ist = excluded.last_updated_ist;
        """
        self._execute(sql, params)
        return trade

    def update_trade_row(self, log_id: str, updates: dict[str, Any]) -> Optional[Trade]:
        lid = str(log_id or "").strip()
        if not lid:
            return None

        trade = self.get_by_log_id(lid)
        if trade is None:
            return None

        patch = dict(updates)
        now_ist = _ist_now_str()
        patch.setdefault("last_updated_utc", now_ist)
        patch.setdefault("last_updated_ist", now_ist)

        # If trade becomes terminal and has no close timestamp, default to now_ist
        if patch.get("status") in _TERMINAL_STATUSES:
            if not patch.get("closed_at_utc") and not patch.get("closed_at_ist"):
                patch["closed_at_utc"] = now_ist
                patch["closed_at_ist"] = now_ist

        # Mirror dates across _ist and _utc
        if "closed_at_utc" in patch and "closed_at_ist" not in patch:
            patch["closed_at_ist"] = patch["closed_at_utc"]
        elif "closed_at_ist" in patch and "closed_at_utc" not in patch:
            patch["closed_at_utc"] = patch["closed_at_ist"]

        trade.apply_updates(patch)
        row_dict = trade.as_row_dict()

        set_clauses: list[str] = []
        params: list[Any] = []
        # Update modified fields and their mirrored counterparts
        keys_to_update = set(patch.keys())
        if "closed_at_utc" in keys_to_update or "closed_at_ist" in keys_to_update:
            keys_to_update.add("closed_at_utc")
            keys_to_update.add("closed_at_ist")
        keys_to_update.add("last_updated_utc")
        keys_to_update.add("last_updated_ist")
        if trade.status == "CLOSED":
            keys_to_update.add("win_loss")

        for key in keys_to_update:
            if key == "log_id":
                continue
            if key in row_dict:
                val = row_dict[key]
                if key == "send_ok" and val is not None:
                    val = 1 if val is True or str(val).lower() in ("true", "1") else 0
                elif val == "":
                    val = None
                set_clauses.append(f"{key} = ?")
                params.append(val)

        if set_clauses:
            params.append(lid)
            sql = f"UPDATE {self.table_name} SET {', '.join(set_clauses)} WHERE log_id = ?;"
            self._execute(sql, params)

        return trade

    def find_log_ids_by_magic(self, symbol: str, trade_magic: int) -> list[str]:
        rows = self._execute(
            f"SELECT log_id FROM {self.table_name} WHERE symbol = ? AND trade_magic = ?;",
            [str(symbol), int(trade_magic)],
        )
        return [str(r["log_id"]) for r in rows if r.get("log_id")]

    def list_trade_rows_by_magic(self, symbol: str, trade_magic: int) -> list[dict[str, Any]]:
        rows = self._execute(
            f"SELECT * FROM {self.table_name} WHERE symbol = ? AND trade_magic = ?;",
            [str(symbol), int(trade_magic)],
        )
        return [Trade.from_row(r).as_row_dict() for r in rows]

    def list_active_trade_rows(self) -> list[dict[str, Any]]:
        rows = self._execute(
            f"SELECT * FROM {self.table_name} WHERE status IS NULL OR status NOT IN "
            "('FAILED_SEND', 'CLOSED', 'REMOVED', 'EXPIRED', 'REJECTED');"
        )
        return [Trade.from_row(r).as_row_dict() for r in rows]

    def list_recent_trade_rows(self, max_age_days: float = 7.0) -> list[dict[str, Any]]:
        cutoff = (
            datetime.now(IST) - timedelta(days=max(0.0, float(max_age_days)))
        ).strftime("%Y-%m-%d %H:%M:%S")
        rows = self._execute(
            f"SELECT * FROM {self.table_name} WHERE send_ok = 1 AND (placed_at_ist >= ? OR placed_at_utc >= ?);",
            [cutoff, cutoff],
        )
        return [Trade.from_row(r).as_row_dict() for r in rows]

    def mark_tp1_post_management(
        self,
        log_ids: Iterable[str],
        *,
        status: str = "TP1_MANAGED",
    ) -> int:
        now_ist = _ist_now_str()
        updated = 0
        for lid in log_ids:
            if not lid:
                continue
            self._execute(
                f"UPDATE {self.table_name} SET status = ?, last_updated_utc = ?, last_updated_ist = ? WHERE log_id = ?;",
                [status, now_ist, now_ist, str(lid).strip()],
            )
            updated += 1
        return updated
