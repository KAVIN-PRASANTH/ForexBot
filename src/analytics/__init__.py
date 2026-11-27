"""Analytics helpers backed by the trade database."""
from .trade_db_logger import (
    append_trade_row,
    find_log_ids_by_magic,
    list_active_trade_rows,
    list_recent_trade_rows,
    mark_tp1_post_management,
    new_log_id,
    refresh_row_from_mt5,
    start_trade_sync_watchdog,
    update_trade_row,
)

__all__ = [
    "append_trade_row",
    "find_log_ids_by_magic",
    "list_active_trade_rows",
    "list_recent_trade_rows",
    "mark_tp1_post_management",
    "new_log_id",
    "refresh_row_from_mt5",
    "start_trade_sync_watchdog",
    "update_trade_row",
]
