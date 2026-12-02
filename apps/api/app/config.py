from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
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
    # How long a fetched Binance price is reused before calling the provider again.
    price_ttl_s: float = 5.0

    # Twelve Data (XAUUSD, GBPUSD, EURUSD). Free plan: 8 requests/min, 800/day.
    # The key is a secret: set it only in apps/api/.env (git-ignored). SecretStr keeps
    # it out of reprs and logs.
    twelvedata_api_key: SecretStr | None = None
    twelvedata_base_url: str = "https://api.twelvedata.com"
    twelvedata_timeout_s: float = 15.0
    twelvedata_per_minute: int = 8
    twelvedata_per_day: int = 800
    # Every price costs one of the 800 daily credits, so reuse it for longer.
    twelvedata_price_ttl_s: float = 60.0
    # Local candle cache (git-ignored). Relative paths resolve from apps/api.
    cache_dir: Path = API_ROOT / ".cache"


@lru_cache
def get_settings() -> Settings:
    return Settings()
