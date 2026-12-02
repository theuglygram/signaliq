"""Registry of the instruments SignalIQ supports.

CONTRACT SIZES ARE ASSUMED DEFAULTS. Brokers differ (e.g. some quote 1 lot of gold
as 100 oz, others as 10 oz or 1 oz; silver is often 5000 oz but not always).
Verify each `contract_size` against your broker's contract specification.

To change a contract size without editing code, create
`apps/api/instruments.override.json` (git-ignored; copy
`instruments.override.example.json`). Overridden values are reported with
`contract_size_source: "override"` and `contract_size_assumed: false`; defaults keep
`contract_size_source: "default"` and `contract_size_assumed: true`. The file is read
once at startup, so restart the API after editing it. An invalid file stops the API
from starting with a message naming the problem (never a silent guess).

Each instrument names its market-data provider and its trading-session calendar
(see app/market/sessions.py).
"""

import json
import os
import re
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path

API_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OVERRIDE_FILE = API_ROOT / "instruments.override.json"
# Set to another path, or to an empty string to disable overrides (the tests do this).
OVERRIDE_ENV = "SIGNALIQ_INSTRUMENTS_OVERRIDE_FILE"


@dataclass(frozen=True)
class Instrument:
    symbol: str
    display_name: str
    aliases: tuple[str, ...]
    price_decimals: int
    # Units of the underlying per 1.00 lot. EDITABLE DEFAULT, verify with the broker.
    contract_size: Decimal
    # Market-data provider ("binance" | "twelvedata") and session calendar
    # ("24x7" | "forex" | "metals", see app/market/sessions.py).
    provider: str = ""
    session: str = "24x7"
    # "default" (assumed, from this file) or "override" (from the override file).
    contract_size_source: str = "default"
    # Typical spread in PRICE points (e.g. 0.30 for gold, 0.00012 for EURUSD). Default 0
    # = "spread not included" in the odds; set it in the override file to include it.
    spread_points: Decimal = Decimal(0)
    spread_source: str = "default"

    @property
    def contract_size_assumed(self) -> bool:
        """True until the user has set the value in the override file."""
        return self.contract_size_source == "default"


DEFAULT_INSTRUMENTS: tuple[Instrument, ...] = (
    Instrument(
        symbol="BTCUSD",
        display_name="Bitcoin / US Dollar",
        aliases=("BTCUSD", "BTC/USD", "BTCUSDT", "BITCOIN", "BTC"),
        price_decimals=2,
        contract_size=Decimal(1),  # ASSUMED: 1 lot = 1 BTC
        provider="binance",
        session="24x7",
    ),
    Instrument(
        symbol="ETHUSD",
        display_name="Ethereum / US Dollar",
        aliases=("ETHUSD", "ETH/USD", "ETHUSDT", "ETHEREUM", "ETH"),
        price_decimals=2,
        contract_size=Decimal(1),  # ASSUMED: 1 lot = 1 ETH
        provider="binance",
        session="24x7",
    ),
    Instrument(
        symbol="EURUSD",
        display_name="Euro / US Dollar",
        aliases=("EURUSD", "EUR/USD", "EURO"),
        price_decimals=5,
        contract_size=Decimal(100000),  # ASSUMED: 1 standard lot = 100,000 EUR
        provider="twelvedata",
        session="forex",
    ),
    Instrument(
        symbol="GBPUSD",
        display_name="British Pound / US Dollar",
        aliases=("GBPUSD", "GBP/USD", "GBP", "POUND", "CABLE"),
        price_decimals=5,
        contract_size=Decimal(100000),  # ASSUMED: 1 standard lot = 100,000 GBP
        provider="twelvedata",
        session="forex",
    ),
    Instrument(
        symbol="XAUUSD",
        display_name="Gold / US Dollar",
        aliases=("XAUUSD", "GOLD", "XAU/USD", "XAU"),
        price_decimals=2,
        contract_size=Decimal(100),  # ASSUMED: 1 lot = 100 troy oz
        provider="twelvedata",
        session="metals",
    ),
    Instrument(
        symbol="XAGUSD",
        display_name="Silver / US Dollar",
        aliases=("XAGUSD", "SILVER", "XAG/USD", "XAG"),
        price_decimals=3,
        contract_size=Decimal(5000),  # ASSUMED: 1 lot = 5,000 troy oz
        provider="twelvedata",
        session="metals",
    ),
)

# Recognised so the parser can say "not supported yet" instead of "unknown instrument".
# Dropped from scope for now.
NOT_SUPPORTED_YET: dict[str, tuple[str, tuple[str, ...]]] = {
    "US30": ("Dow Jones 30 index", ("US30", "DJ30", "DOW JONES", "DOW")),
    "US100": ("Nasdaq 100 index", ("US100", "NAS100", "NASDAQ", "USTEC")),
}


class InstrumentOverrideError(ValueError):
    pass


def apply_overrides(
    instruments: tuple[Instrument, ...], data: object, source: str = "override file"
) -> tuple[Instrument, ...]:
    """Instruments with contract sizes taken from an override document.

    Format: {"contract_sizes": {"XAUUSD": 100}, "spread_points": {"XAUUSD": 0.3}}.
    Keys starting with "_" are comments and ignored.
    """
    if not isinstance(data, dict):
        raise InstrumentOverrideError(f"{source}: expected a JSON object.")
    allowed = ("contract_sizes", "spread_points")
    unknown_keys = [k for k in data if k not in allowed and not str(k).startswith("_")]
    if unknown_keys:
        raise InstrumentOverrideError(
            f"{source}: unknown key(s) {unknown_keys}. Supported: {', '.join(allowed)}."
        )
    sizes = _numbers(instruments, data.get("contract_sizes", {}), "contract_sizes", source)
    spreads = _numbers(
        instruments, data.get("spread_points", {}), "spread_points", source, allow_zero=True
    )
    out = []
    for i in instruments:
        if i.symbol in sizes:
            i = replace(i, contract_size=sizes[i.symbol], contract_size_source="override")
        if i.symbol in spreads:
            i = replace(i, spread_points=spreads[i.symbol], spread_source="override")
        out.append(i)
    return tuple(out)


def _numbers(
    instruments: tuple[Instrument, ...],
    section: object,
    name: str,
    source: str,
    allow_zero: bool = False,
) -> dict[str, Decimal]:
    if not isinstance(section, dict):
        raise InstrumentOverrideError(f"{source}: '{name}' must be an object.")
    by_symbol = {i.symbol: i for i in instruments}
    overrides: dict[str, Decimal] = {}
    for symbol, raw in section.items():
        if symbol.startswith("_"):
            continue
        if symbol not in by_symbol:
            raise InstrumentOverrideError(
                f"{source}: unknown symbol '{symbol}'. Known: {', '.join(by_symbol)}."
            )
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            raise InstrumentOverrideError(f"{source}: {symbol} must be a number, got {raw!r}.")
        try:
            value = Decimal(str(raw))
        except InvalidOperation:
            raise InstrumentOverrideError(
                f"{source}: {symbol} must be a number, got {raw!r}."
            ) from None
        if not value.is_finite() or value < 0 or (value == 0 and not allow_zero):
            raise InstrumentOverrideError(
                f"{source}: {name}.{symbol} must be {'>= 0' if allow_zero else 'positive'}, "
                f"got {raw!r}."
            )
        overrides[symbol] = value
    return overrides


def load_instruments() -> tuple[Instrument, ...]:
    raw_path = os.environ.get(OVERRIDE_ENV)
    if raw_path == "":
        return DEFAULT_INSTRUMENTS
    path = Path(raw_path) if raw_path else DEFAULT_OVERRIDE_FILE
    if not path.exists():
        return DEFAULT_INSTRUMENTS
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise InstrumentOverrideError(f"{path}: not valid JSON ({exc}).") from exc
    return apply_overrides(DEFAULT_INSTRUMENTS, data, source=str(path))


INSTRUMENTS: tuple[Instrument, ...] = load_instruments()

_SEPARATORS = re.compile(r"[\s/\-_]+")
_QUOTES = ("USDT", "USD")


def _normalize(name: str) -> str:
    return _SEPARATORS.sub("", name.strip().upper())


_BY_ALIAS: dict[str, Instrument] = {
    _normalize(alias): inst for inst in INSTRUMENTS for alias in inst.aliases
}


def lookup_instrument(name: str) -> Instrument | None:
    """Exact lookup of one name, ignoring case, slashes, dashes and spaces."""
    return _BY_ALIAS.get(_normalize(name))


def _alias_regex(alias: str) -> str:
    parts = [p for p in _SEPARATORS.split(alias.upper()) if p]
    # Treat "BTCUSDT" like "BTC/USDT" so "btc-usdt" or "btc usdt" also match.
    if len(parts) == 1:
        for quote in _QUOTES:
            word = parts[0]
            if word.endswith(quote) and len(word) - len(quote) == 3:
                parts = [word[:3], quote]
                break
    body = r"[\s/\-_]*".join(re.escape(p) for p in parts)
    return rf"(?<![A-Z0-9]){body}(?![A-Z0-9])"


# Longest aliases first so "BTC/USD" is preferred over "BTC" at the same position.
_FIND_PATTERNS: tuple[tuple[re.Pattern[str], Instrument], ...] = tuple(
    (re.compile(_alias_regex(alias)), inst)
    for inst, alias in sorted(
        ((inst, alias) for inst in INSTRUMENTS for alias in inst.aliases),
        key=lambda pair: -len(pair[1]),
    )
)

_NOT_SUPPORTED_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(_alias_regex(alias)), symbol)
    for symbol, alias in sorted(
        (
            (symbol, alias)
            for symbol, (_, aliases) in NOT_SUPPORTED_YET.items()
            for alias in aliases
        ),
        key=lambda pair: -len(pair[1]),
    )
)


def find_instruments(text: str) -> list[tuple[Instrument, int, int]]:
    """Find every supported-instrument mention in free text.

    Returns (instrument, start, end) spans. Case-insensitive; tolerant of
    slashes, dashes and spaces inside pair names ("btc / usd", "XAU-USD").
    """
    upper = text.upper()
    hits: list[tuple[Instrument, int, int]] = []
    for pattern, inst in _FIND_PATTERNS:
        for m in pattern.finditer(upper):
            hits.append((inst, m.start(), m.end()))
    return hits


def find_not_supported(text: str) -> list[tuple[str, int, int]]:
    """Mentions of recognised but not-yet-supported instruments: (symbol, start, end)."""
    upper = text.upper()
    return [
        (symbol, m.start(), m.end())
        for pattern, symbol in _NOT_SUPPORTED_PATTERNS
        for m in pattern.finditer(upper)
    ]
