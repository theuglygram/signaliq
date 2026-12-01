from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, read from SIGNALIQ_* env vars or a local .env file."""

    model_config = SettingsConfigDict(
        env_prefix="SIGNALIQ_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "SignalIQ API"
    version: str = "0.1.0"
    log_level: str = "INFO"
    # In env vars, give a JSON list: SIGNALIQ_CORS_ORIGINS=["http://localhost:3000"]
    cors_origins: list[str] = ["http://localhost:3000"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
