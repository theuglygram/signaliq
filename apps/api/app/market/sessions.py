"""Market sessions: when an instrument trades, so closures are not mistaken for gaps.

Two calendars:
- ALWAYS_OPEN (crypto): trades 24/7. Every candle slot is expected.
- WeeklySession (forex, metals): closed every weekend, from Friday 17:00 New York
  time until Sunday 17:00 (forex) or 18:00 (metals) New York time. New York time
  follows US daylight saving, so in UTC the closure moves by an hour twice a year.

Daily candles for weekly-session instruments use the forex "New York close": a trading
day runs 17:00 -> 17:00 New York time and is labelled by the date it ends on, stored as
00:00 UTC of that date. Monday's bar therefore includes the Sunday-evening open. There
are 5 daily bars per week (Mon-Fri).

NOT MODELLED: public holidays and early closes (Christmas, New Year, US holidays,
metals' daily 17:00-18:00 maintenance break). Providers may return quiet or flat
candles for those; they are kept as delivered and are not counted as missing data.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.market.timeframes import Timeframe, align_down, align_up

NEW_YORK = ZoneInfo("America/New_York")
DAY_MS = 86_400_000


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def utc_midnight_ms(d: date) -> int:
    return _ms(datetime.combine(d, time(0), UTC))


@dataclass(frozen=True)
class MarketState:
    open: bool
    # When closed: when it closed and when it reopens. When open: the next close.
    closed_since_ms: int | None
    reopens_at_ms: int | None
    next_close_ms: int | None


class SessionCalendar(ABC):
    name: str

    @abstractmethod
    def closures(self, start_ms: int, end_ms: int) -> list[tuple[int, int]]:
        """[close, reopen) windows that overlap [start_ms, end_ms], ascending."""

    @abstractmethod
    def in_session(self, open_ms: int, timeframe: Timeframe) -> bool:
        """Whether a candle with this open time (or D1 label) is expected to exist."""

    @abstractmethod
    def expected_count(self, first_ms: int, last_ms: int, timeframe: Timeframe) -> int:
        """Number of expected candle slots with open time in [first_ms, last_ms]."""

    def state(self, now_ms: int) -> MarketState:
        for close, reopen in self.closures(now_ms - 7 * DAY_MS, now_ms + 14 * DAY_MS):
            if close <= now_ms < reopen:
                return MarketState(False, close, reopen, None)
            if close > now_ms:
                return MarketState(True, None, None, close)
        return MarketState(True, None, None, None)

    def window_start(self, end_ms: int, timeframe: Timeframe, count: int) -> int:
        """Earliest open time such that [start, end_ms] holds `count` expected slots."""
        step = timeframe.ms
        start = end_ms - (count - 1) * step
        for _ in range(100):
            have = self.expected_count(start, end_ms, timeframe)
            if have >= count:
                return start
            start -= (count - have) * step
        return start


class AlwaysOpen(SessionCalendar):
    name = "24x7"

    def closures(self, start_ms: int, end_ms: int) -> list[tuple[int, int]]:
        return []

    def in_session(self, open_ms: int, timeframe: Timeframe) -> bool:
        return True

    def expected_count(self, first_ms: int, last_ms: int, timeframe: Timeframe) -> int:
        if last_ms < first_ms:
            return 0
        return (align_down(last_ms, timeframe) - align_up(first_ms, timeframe)) // timeframe.ms + 1


class WeeklySession(SessionCalendar):
    """Closed from Friday `close_at` to Sunday `reopen_at`, New York time."""

    def __init__(self, name: str, close_at: time, reopen_at: time, day_end: time) -> None:
        self.name = name
        self.close_at = close_at
        self.reopen_at = reopen_at
        self.day_end = day_end  # end of the trading day used for D1 bars

    def closures(self, start_ms: int, end_ms: int) -> list[tuple[int, int]]:
        first = datetime.fromtimestamp(start_ms / 1000, NEW_YORK).date() - timedelta(days=7)
        last = datetime.fromtimestamp(end_ms / 1000, NEW_YORK).date() + timedelta(days=7)
        friday = first + timedelta(days=(4 - first.weekday()) % 7)
        out: list[tuple[int, int]] = []
        while friday <= last:
            close = _ms(datetime.combine(friday, self.close_at, NEW_YORK))
            reopen = _ms(datetime.combine(friday + timedelta(days=2), self.reopen_at, NEW_YORK))
            if reopen > start_ms and close <= end_ms:
                out.append((close, reopen))
            friday += timedelta(days=7)
        return out

    # -- trading days (D1) ----------------------------------------------------------------

    def trading_date(self, ms: int) -> date:
        """The trading date an instant belongs to (the day ends at `day_end` New York)."""
        local = datetime.fromtimestamp(ms / 1000, NEW_YORK)
        shift = timedelta(hours=24 - self.day_end.hour, minutes=-self.day_end.minute)
        return (local + shift).date()

    def trading_day_bounds(self, label_ms: int) -> tuple[int, int]:
        """[start, end) in UTC ms of the trading day labelled `label_ms` (00:00 UTC)."""
        d = datetime.fromtimestamp(label_ms / 1000, UTC).date()
        start = _ms(datetime.combine(d - timedelta(days=1), self.day_end, NEW_YORK))
        end = _ms(datetime.combine(d, self.day_end, NEW_YORK))
        return start, end

    # -- slots ------------------------------------------------------------------------------

    def in_session(self, open_ms: int, timeframe: Timeframe) -> bool:
        if timeframe == Timeframe.D1:
            return datetime.fromtimestamp(open_ms / 1000, UTC).weekday() < 5
        end = open_ms + timeframe.ms
        for close, reopen in self.closures(open_ms, end):
            if close <= open_ms and end <= reopen:
                return False  # the whole candle lies inside the weekend closure
        return True

    def expected_count(self, first_ms: int, last_ms: int, timeframe: Timeframe) -> int:
        if last_ms < first_ms:
            return 0
        step = timeframe.ms
        first, last = align_up(first_ms, timeframe), align_down(last_ms, timeframe)
        if last < first:
            return 0
        if timeframe == Timeframe.D1:
            return sum(1 for t in range(first, last + 1, DAY_MS) if self.in_session(t, timeframe))
        total = (last - first) // step + 1
        for close, reopen in self.closures(first, last + step):
            # Slots entirely inside [close, reopen) that also fall in [first, last].
            a = max(align_up(close, timeframe), first)
            b = min(align_down(reopen - step, timeframe), last)
            if b >= a:
                total -= (b - a) // step + 1
        return total


ALWAYS_OPEN = AlwaysOpen()
FOREX = WeeklySession("forex", close_at=time(17), reopen_at=time(17), day_end=time(17))
METALS = WeeklySession("metals", close_at=time(17), reopen_at=time(18), day_end=time(17))

CALENDARS: dict[str, SessionCalendar] = {c.name: c for c in (ALWAYS_OPEN, FOREX, METALS)}
