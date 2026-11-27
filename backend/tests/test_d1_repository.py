from app.config import get_settings
from app.repositories import get_default_repository
from app.repositories.d1_trade_repository import D1TradeRepository


def test_d1_repository_initialization(monkeypatch) -> None:
    monkeypatch.setenv("DB_BACKEND", "cloudflare")
    monkeypatch.setenv("CF_ACCOUNT_ID", "test-account-id")
    monkeypatch.setenv("CF_DATABASE_ID", "test-database-id")
    monkeypatch.setenv("CF_API_TOKEN", "test-api-token")
    get_settings.cache_clear()

    repo = get_default_repository()
    assert isinstance(repo, D1TradeRepository)
    assert repo.account_id == "test-account-id"
    assert repo.database_id == "test-database-id"
    get_settings.cache_clear()
