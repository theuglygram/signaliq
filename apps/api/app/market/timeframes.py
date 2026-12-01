from enum import StrEnum

MINUTE_MS = 60_000


class Timeframe(StrEnum):
    M5 = "M5"
    M15 = "M15"
    H1 = "H1"
    H4 = "H4"
    D1 = "D1"

    @property
    def ms(self) -> int:
        return _DURATION_MS[self]


_DURATION_MS = {
    Timeframe.M5: 5 * MINUTE_MS,
    Timeframe.M15: 15 * MINUTE_MS,
    Timeframe.H1: 60 * MINUTE_MS,
    Timeframe.H4: 240 * MINUTE_MS,
    Timeframe.D1: 1440 * MINUTE_MS,
}


def align_down(ms: int, timeframe: Timeframe) -> int:
    """Open time of the candle containing `ms`.

    All supported timeframes divide a UTC day, and the Unix epoch starts at UTC
    midnight, so candles are aligned to multiples of the duration since the epoch.
    """
    return (ms // timeframe.ms) * timeframe.ms


def align_up(ms: int, timeframe: Timeframe) -> int:
    return -((-ms) // timeframe.ms) * timeframe.ms


def last_closed_open_time(now_ms: int, timeframe: Timeframe) -> int:
    """Open time of the most recent candle that has fully closed at `now_ms`."""
    return align_down(now_ms, timeframe) - timeframe.ms
