"""SQLite cache of CLOSED candles (stdlib sqlite3).

Two tables:
- candles:  one row per (symbol, timeframe, open_time). Only closed candles are ever
            written; the provider filters by its own server clock.
- coverage: merged [start, end] open-time ranges already fetched from the provider.
            A missing candle inside a covered range is a real exchange gap and is
            not re-fetched; anything outside coverage is fetched on demand.

Prices are stored as REAL (float64), matching the DataFrame dtype; see candles.py.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from app.market.candles import COLUMNS, empty_frame, frame_from_rows
from app.market.timeframes import Timeframe

_SCHEMA = """
CREATE TABLE IF NOT EXISTS candles (
    symbol     TEXT    NOT NULL,
    timeframe  TEXT    NOT NULL,
    open_time  INTEGER NOT NULL,
    open       REAL    NOT NULL,
    high       REAL    NOT NULL,
    low        REAL    NOT NULL,
    close      REAL    NOT NULL,
    volume     REAL    NOT NULL,
    PRIMARY KEY (symbol, timeframe, open_time)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS coverage (
    symbol     TEXT    NOT NULL,
    timeframe  TEXT    NOT NULL,
    start_ms   INTEGER NOT NULL,
    end_ms     INTEGER NOT NULL,
    PRIMARY KEY (symbol, timeframe, start_ms)
) WITHOUT ROWID;
"""


class CandleCache:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    # -- coverage ------------------------------------------------------------------

    def coverage(self, symbol: str, timeframe: Timeframe) -> list[tuple[int, int]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT start_ms, end_ms FROM coverage WHERE symbol=? AND timeframe=? "
                "ORDER BY start_ms",
                (symbol, timeframe.value),
            ).fetchall()
        return [(int(s), int(e)) for s, e in rows]

    def missing_ranges(
        self, symbol: str, timeframe: Timeframe, start: int, end: int
    ) -> list[tuple[int, int]]:
        """Open-time ranges within [start, end] that have never been fetched."""
        step = timeframe.ms
        missing: list[tuple[int, int]] = []
        cursor = start
        for s, e in self.coverage(symbol, timeframe):
            if e < cursor:
                continue
            if s > end:
                break
            if s > cursor:
                missing.append((cursor, min(s - step, end)))
            cursor = max(cursor, e + step)
            if cursor > end:
                break
        if cursor <= end:
            missing.append((cursor, end))
        return missing

    # -- read / write ------------------------------------------------------------------

    def store(
        self,
        symbol: str,
        timeframe: Timeframe,
        frame: pd.DataFrame,
        covered_start: int,
        covered_end: int,
    ) -> None:
        """Save closed candles and mark [covered_start, covered_end] as fetched."""
        frame = frame[
            (frame["open_time"] >= covered_start) & (frame["open_time"] <= covered_end)
        ]
        rows = [
            (symbol, timeframe.value, int(r.open_time), r.open, r.high, r.low, r.close, r.volume)
            for r in frame.itertuples(index=False)
        ]
        step = timeframe.ms
        with closing(self._connect()) as conn, conn:
            conn.executemany(
                "INSERT OR REPLACE INTO candles VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows
            )
            if covered_start <= covered_end:
                existing = conn.execute(
                    "SELECT start_ms, end_ms FROM coverage WHERE symbol=? AND timeframe=?",
                    (symbol, timeframe.value),
                ).fetchall()
                merged = _merge([*existing, (covered_start, covered_end)], step)
                conn.execute(
                    "DELETE FROM coverage WHERE symbol=? AND timeframe=?",
                    (symbol, timeframe.value),
                )
                conn.executemany(
                    "INSERT INTO coverage VALUES (?, ?, ?, ?)",
                    [(symbol, timeframe.value, s, e) for s, e in merged],
                )

    def load(self, symbol: str, timeframe: Timeframe, start: int, end: int) -> pd.DataFrame:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT {', '.join(COLUMNS)} FROM candles "
                "WHERE symbol=? AND timeframe=? AND open_time BETWEEN ? AND ? "
                "ORDER BY open_time",
                (symbol, timeframe.value, start, end),
            ).fetchall()
        return frame_from_rows(rows) if rows else empty_frame()

    def summary(self, symbol: str, timeframe: Timeframe) -> tuple[int, int | None, int | None]:
        """(count, first_open_time, last_open_time) of cached candles."""
        with closing(self._connect()) as conn:
            count, first, last = conn.execute(
                "SELECT COUNT(*), MIN(open_time), MAX(open_time) FROM candles "
                "WHERE symbol=? AND timeframe=?",
                (symbol, timeframe.value),
            ).fetchone()
        return int(count), first, last


def _merge(ranges: list[tuple[int, int]], step: int) -> list[tuple[int, int]]:
    """Merge overlapping or touching [start, end] ranges (touching = gap of one step)."""
    merged: list[tuple[int, int]] = []
    for s, e in sorted(ranges):
        if merged and s <= merged[-1][1] + step:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged
