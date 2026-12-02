"""Market-data errors. None of these ever fall back to substitute data."""

from app.errors import AppError


class UnknownSymbolError(AppError):
    status_code = 404
    code = "unknown_symbol"


class MarketNotConnectedError(AppError):
    status_code = 501
    code = "market_not_connected"


class ProviderError(AppError):
    """The provider answered, but not with usable data."""

    status_code = 502
    code = "provider_error"


class ProviderBadDataError(ProviderError):
    code = "provider_bad_data"


class ProviderUnavailableError(ProviderError):
    code = "provider_unavailable"


class ProviderTimeoutError(ProviderError):
    status_code = 504
    code = "provider_timeout"


class ProviderGeoBlockedError(ProviderError):
    code = "provider_geo_blocked"


class ProviderRateLimitedError(ProviderError):
    status_code = 503
    code = "provider_rate_limited"

    def __init__(self, message: str, *, retry_after_s: int) -> None:
        super().__init__(
            message,
            details={"retry_after_seconds": retry_after_s},
            headers={"Retry-After": str(retry_after_s)},
        )
        self.retry_after_s = retry_after_s


class ProviderNotConfiguredError(ProviderError):
    """The provider needs an API key (or other setting) that is not set."""

    status_code = 503
    code = "provider_not_configured"


class ProviderAuthError(ProviderError):
    """The provider rejected our credentials. The key itself is never included."""

    code = "provider_auth_failed"


class ProviderDailyLimitError(ProviderRateLimitedError):
    """Our daily request budget for this provider is used up."""

    code = "provider_daily_limit"
