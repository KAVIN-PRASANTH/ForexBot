# Backend Scaffold

This folder is a cloud-ready backend scaffold for migrating analytics storage
from Excel to MySQL without changing the live bot yet.

## Goals

- Keep the current MT5/Telegram bot in `src/` and `main.py` unchanged.
- Build a separate backend service boundary now.
- Use SQLAlchemy + Alembic for professional schema management.
- Keep a clean path to later dual-write or full cutover.

## Layout

```text
backend/
├── app/
│   ├── api/            # FastAPI entrypoints and routes
│   ├── db/             # SQLAlchemy base, sessions, models
│   ├── repositories/   # DB access layer
│   └── services/       # orchestration / cutover helpers
├── migrations/         # Alembic environment + future revisions
├── tests/              # backend-only tests
├── pyproject.toml      # backend-only dependencies
└── .env.example        # backend environment variables
```

## Cutover Path

1. Build the backend schema and repository layer here.
2. Add a bot-side adapter later that can dual-write:
   - keep Excel as the live source of truth
   - also write snapshots/updates into MySQL
3. Compare data in both stores until confidence is high.
4. Switch reads from Excel to MySQL.
5. Remove Excel writes after the backend is proven stable.

## Important Note

`refresh_row_from_mt5()` and the live MT5 watchdog logic should stay close to
the bot runtime because they depend on MetaTrader5 access. The backend should
own persistence and query access; the bot should own MT5 observation until the
whole runtime is moved to cloud.
