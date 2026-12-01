from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

API_ROOT = Path(__file__).resolve().parent.parent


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

    # Market data (Binance public API, no key). Alternative if blocked:
    # SIGNALIQ_BINANCE_BASE_URL=https://data-api.binance.vision
    binance_base_url: str = "https://api.binance.com"
    binance_timeout_s: float = 10.0
    # How long a fetched latest price is reused before calling the provider again.
    price_ttl_s: float = 5.0
    # Local candle cache (git-ignored). Relative paths resolve from apps/api.
    cache_dir: Path = API_ROOT / ".cache"


@lru_cache
def get_settings() -> Settings:
    return Settings()
