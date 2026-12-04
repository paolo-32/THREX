"""Application settings, read from environment variables (prefix THREX_) and `.env`."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="THREX_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://threx:threx@localhost:5432/threx"


@lru_cache
def get_settings() -> Settings:
    return Settings()
