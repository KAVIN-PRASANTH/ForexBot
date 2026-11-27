"""Backend configuration loaded from environment variables."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_ENV_FILE = _BACKEND_ROOT / ".env"


class Settings(BaseSettings):
    """Runtime settings for the Cloudflare D1 + FastAPI backend service."""

    db_backend: str = Field("cloudflare", alias="DB_BACKEND")
    cf_account_id: str | None = Field(None, alias="CF_ACCOUNT_ID")
    cf_database_id: str | None = Field(None, alias="CF_DATABASE_ID")
    cf_api_token: str | None = Field(None, alias="CF_API_TOKEN")
    d1_table_name: str = Field("justmarket", alias="D1_TABLE_NAME")

    api_host: str = Field("0.0.0.0", alias="API_HOST")
    api_port: int = Field(8000, alias="API_PORT")

    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return a cached settings instance for the process lifetime."""
    return Settings()
