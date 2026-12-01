"""Registry of the instruments SignalIQ supports.

CONTRACT SIZES ARE ASSUMED DEFAULTS. Brokers differ (e.g. some quote 1 lot of gold
as 100 oz, others as 10 oz or 1 oz; silver is often 5000 oz but not always).
Verify each `contract_size` against your broker's contract specification and edit
it here. Every value is exposed to clients with `contract_size_assumed: true`
until it has been verified.
"""

import re
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Instrument:
    symbol: str
    display_name: str
    aliases: tuple[str, ...]
    price_decimals: int
    # Units of the underlying per 1.00 lot. EDITABLE DEFAULT, verify with the broker.
    contract_size: Decimal
    # Stays True until the contract size has been checked against a real broker spec.
    contract_size_assumed: bool = True


INSTRUMENTS: tuple[Instrument, ...] = (
    Instrument(
        symbol="BTCUSD",
        display_name="Bitcoin / US Dollar",
        aliases=("BTCUSD", "BTC/USD", "BTCUSDT", "BITCOIN", "BTC"),
        price_decimals=2,
        contract_size=Decimal(1),  # ASSUMED: 1 lot = 1 BTC
    ),
    Instrument(
        symbol="ETHUSD",
        display_name="Ethereum / US Dollar",
        aliases=("ETHUSD", "ETH/USD", "ETHUSDT", "ETHEREUM", "ETH"),
        price_decimals=2,
        contract_size=Decimal(1),  # ASSUMED: 1 lot = 1 ETH
    ),
    Instrument(
        symbol="EURUSD",
        display_name="Euro / US Dollar",
        aliases=("EURUSD", "EUR/USD", "EURO"),
        price_decimals=5,
        contract_size=Decimal(100000),  # ASSUMED: 1 standard lot = 100,000 EUR
    ),
    Instrument(
        symbol="XAUUSD",
        display_name="Gold / US Dollar",
        aliases=("XAUUSD", "GOLD", "XAU/USD", "XAU"),
        price_decimals=2,
        contract_size=Decimal(100),  # ASSUMED: 1 lot = 100 troy oz
    ),
    Instrument(
        symbol="XAGUSD",
        display_name="Silver / US Dollar",
        aliases=("XAGUSD", "SILVER", "XAG/USD", "XAG"),
        price_decimals=3,
        contract_size=Decimal(5000),  # ASSUMED: 1 lot = 5,000 troy oz
    ),
)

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
