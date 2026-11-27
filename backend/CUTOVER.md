# Analytics Boundary

## Current State

- The live bot writes analytics rows directly to MySQL table ``realxm`` through `src/analytics/trade_db_logger.py`.
- Legacy rows remain in ``all_trade_data`` and ``xm``; new writes use ``realxm`` only.
- MT5 polling, TP1 management, and watchdog behavior remain inside the bot runtime.
- The backend project owns the SQLAlchemy models, repository, and schema migrations.

## Current Function Mapping

| Bot analytics call | Backend path |
| --- | --- |
| `append_trade_row(row)` | `TradeRepository.upsert_trade_row(row)` |
| `update_trade_row(log_id, updates)` | `TradeRepository.update_trade_row(log_id, updates)` |
| `find_log_ids_by_magic(symbol, magic)` | `TradeRepository.find_log_ids_by_magic(symbol, magic)` |
| `list_active_trade_rows()` | `TradeRepository.list_active_trade_rows()` |
| `list_recent_trade_rows(days)` | `TradeRepository.list_recent_trade_rows(days)` |
| `mark_tp1_post_management(log_ids, symbol, magic)` | `TradeRepository.update_trade_row(...)` plus bot-side MT5 refresh |

## Important Boundary

The backend owns persistence.
The bot continues to own live MT5 observation/execution until the runtime itself
is moved to cloud.
