"""Request budget for providers with hard quotas (Twelve Data free plan: 8/min, 800/day).

- Per minute: at most `per_minute` requests in any rolling 60 s window (plus a small
  safety margin). A rolling window is stricter than the provider's per-clock-minute
  count, so it can never exceed it. When the window is full, `acquire()` waits for
  the next free slot (requests are spaced, not dropped), up to `max_wait_s`.
- Per day: at most `per_day` requests per UTC day. When used up, `acquire()` raises
  `ProviderDailyLimitError` until 00:00 UTC.
- Every request is recorded in SQLite BEFORE it is sent (a failed request still costs
  a credit at Twelve Data), so usage survives API restarts and reloads.
- If the provider itself reports the minute or the day as used up (e.g. requests made
  from another tool with the same key), `block_until()` / `mark_day_exhausted()` stop
  further calls without spending more credits.

The count only includes requests made by SignalIQ; Twelve Data's dashboard is the
authority if the key is also used elsewhere.
"""

import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.market.errors import ProviderDailyLimitError, ProviderRateLimitedError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS provider_requests (
    provider TEXT    NOT NULL,
    at_ms    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS provider_requests_idx ON provider_requests (provider, at_ms);
CREATE TABLE IF NOT EXISTS provider_exhausted (
    provider TEXT NOT NULL,
    day      TEXT NOT NULL,
    PRIMARY KEY (provider, day)
) WITHOUT ROWID;
"""

WINDOW_MS = 60_000
_SAFETY_MS = 1_000  # clocks differ; leave a second of slack on the rolling window


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def utc_day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%d")


def next_utc_midnight_ms(ms: int) -> int:
    d = datetime.fromtimestamp(ms / 1000, UTC).date() + timedelta(days=1)
    return int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp() * 1000)


@dataclass(frozen=True)
class BudgetUsage:
    provider: str
    day: str  # UTC date, YYYY-MM-DD
    used_today: int
    daily_limit: int
    per_minute_limit: int
    used_last_minute: int
    exhausted: bool
    resets_at_ms: int


class RequestBudget:
    def __init__(
        self,
        path: Path,
        provider: str,
        *,
        per_minute: int = 8,
        per_day: int = 800,
        max_wait_s: float = 75.0,
        clock_ms: Callable[[], int] = _now_ms,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.provider = provider
        self.per_minute = per_minute
        self.per_day = per_day
        self.max_wait_ms = int(max_wait_s * 1000)
        self._clock_ms = clock_ms
        self._sleep = sleep
        self._lock = threading.Lock()  # one request decision at a time (spacing)
        self._blocked_until_ms = 0
        with closing(self._connect()) as conn, conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    # -- queries -----------------------------------------------------------------------

    def _day_start_ms(self, now: int) -> int:
        return next_utc_midnight_ms(now) - 86_400_000

    def _counts(self, conn: sqlite3.Connection, now: int) -> tuple[int, list[int], bool]:
        day_start = self._day_start_ms(now)
        (used,) = conn.execute(
            "SELECT COUNT(*) FROM provider_requests WHERE provider=? AND at_ms>=?",
            (self.provider, day_start),
        ).fetchone()
        recent = [
            int(r[0])
            for r in conn.execute(
                "SELECT at_ms FROM provider_requests WHERE provider=? AND at_ms>? "
                "ORDER BY at_ms",
                (self.provider, now - WINDOW_MS - _SAFETY_MS),
            )
        ]
        exhausted = (
            conn.execute(
                "SELECT 1 FROM provider_exhausted WHERE provider=? AND day=?",
                (self.provider, utc_day(now)),
            ).fetchone()
            is not None
        )
        return int(used), recent, exhausted

    def usage(self) -> BudgetUsage:
        now = self._clock_ms()
        with closing(self._connect()) as conn:
            used, recent, exhausted = self._counts(conn, now)
        return BudgetUsage(
            provider=self.provider,
            day=utc_day(now),
            used_today=used,
            daily_limit=self.per_day,
            per_minute_limit=self.per_minute,
            used_last_minute=sum(1 for t in recent if t > now - WINDOW_MS),
            exhausted=exhausted or used >= self.per_day,
            resets_at_ms=next_utc_midnight_ms(now),
        )

    # -- spending ------------------------------------------------------------------------

    def acquire(self) -> None:
        """Wait for a free per-minute slot, then record one request. Raises when the
        daily budget is used up or the wait would exceed `max_wait_s`."""
        with self._lock:
            while True:
                now = self._clock_ms()
                with closing(self._connect()) as conn, conn:
                    used, recent, exhausted = self._counts(conn, now)
                    if exhausted or used >= self.per_day:
                        reset = next_utc_midnight_ms(now)
                        raise ProviderDailyLimitError(
                            f"The daily {self.provider} request budget is used up "
                            f"({min(used, self.per_day)}/{self.per_day} today). It resets at "
                            "00:00 UTC. Cached candles are still served.",
                            retry_after_s=max(1, -(-(reset - now) // 1000)),
                        )
                    wait = 0
                    if now < self._blocked_until_ms:
                        wait = self._blocked_until_ms - now
                    if len(recent) >= self.per_minute:
                        oldest = recent[-self.per_minute]
                        wait = max(wait, oldest + WINDOW_MS + _SAFETY_MS - now)
                    if wait <= 0:
                        conn.execute(
                            "INSERT INTO provider_requests VALUES (?, ?)", (self.provider, now)
                        )
                        conn.execute(
                            "DELETE FROM provider_requests WHERE provider=? AND at_ms<?",
                            (self.provider, now - 3 * 86_400_000),
                        )
                        return
                if wait > self.max_wait_ms:
                    raise ProviderRateLimitedError(
                        f"The {self.provider} per-minute limit ({self.per_minute}/min) is "
                        f"reached. Try again in {-(-wait // 1000)}s.",
                        retry_after_s=max(1, -(-wait // 1000)),
                    )
                self._sleep(wait / 1000)

    def block_until(self, until_ms: int) -> None:
        """The provider said the minute is used up: send nothing before `until_ms`."""
        self._blocked_until_ms = max(self._blocked_until_ms, until_ms)

    def mark_day_exhausted(self) -> None:
        """The provider said the day is used up: send nothing until 00:00 UTC."""
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT OR IGNORE INTO provider_exhausted VALUES (?, ?)",
                (self.provider, utc_day(self._clock_ms())),
            )
