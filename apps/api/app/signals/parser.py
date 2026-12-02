"""Deterministic, rule-based trading-signal parser.

No network calls, no LLM, no market data. Anything it cannot read with confidence
is reported as an error or warning instead of being guessed.

How it works: the text is normalised (Unicode NFKC, upper case, emojis and other
symbols replaced by spaces), then fields are extracted in a fixed order. Every
matched span is blanked out after extraction so one number is never claimed by
two fields (e.g. "SL at 59400" is never also read as an "at <entry>").
"""

import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal

from app.instruments import (
    INSTRUMENTS,
    NOT_SUPPORTED_YET,
    Instrument,
    find_instruments,
    find_not_supported,
)
from app.signals.models import InstrumentInfo, Issue, ParsedSignal, TakeProfit

_NUM = r"(?:\d[\d,]*(?:\.\d+)?|\.\d+)"
# Optional label/value separator: colon, equals, dash, "@" or the word "AT".
_SEP = r"[\s:=\-@]*(?:AT(?![A-Z])[\s:=\-@]*)?"
_RANGE_TAIL = rf"(?:\s*(?:-|TO(?![A-Z]))\s*({_NUM}))?"
_THOUSANDS = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$")

_PENDING_RE = re.compile(
    r"(?<![A-Z])(BUY|SELL)[\s\-_]*(STOP|LIMIT)(?![A-Z])(?![\s\-_]*LOSS)"
)
_PLAIN_RE = re.compile(r"(?<![A-Z])(BUY|SELL|LONG|SHORT)(?![A-Z])")
_MARKET_RE = re.compile(r"(?<![A-Z])(?:NOW|MARKET|MKT|INSTANT)(?![A-Z])")
_SL_RE = re.compile(
    rf"(?<![A-Z])(?:STOP[\s\-_]*LOSS|S\s*/\s*L|SL)(?![A-Z]){_SEP}({_NUM})"
)
_TP_RE = re.compile(
    r"(?<![A-Z])(?:TAKE[\s\-_]*PROFIT|T\s*/\s*P|TARGETS?|TP)(?![A-Z])"
    r"(?:\s*#?\s*(\d)(?=\s*[:=\-@)]|\s+\.?\d))?"
    rf"{_SEP}({_NUM})"
)
_LOT_PREFIX_RE = re.compile(
    r"(?<![A-Z])(?:LOT[\s\-_]*SIZE|POSITION[\s\-_]*SIZE|LOTS?|VOLUME|VOL|SIZE|QTY|QUANTITY)"
    rf"(?![A-Z]){_SEP}({_NUM})"
)
_LOT_SUFFIX_RE = re.compile(rf"(?<![\d.,])({_NUM})\s*LOTS?(?![A-Z])")
_ENTRY_RE = re.compile(
    r"(?<![A-Z])(?:ENTRY(?:[\s\-_]*(?:PRICE|POINT|ZONE|LEVEL))?|ENTER(?:[\s\-_]*AT)?"
    r"|OPEN(?:[\s\-_]*PRICE)?|PRICE|@|AT)(?![A-Z])"
    rf"{_SEP}({_NUM}){_RANGE_TAIL}"
)
# A bare number right after the order phrase, e.g. "BUY LIMIT EURUSD 1.08450".
_ADJACENT_ENTRY_RE = re.compile(rf"[\s,/]*@?[\s,/]*({_NUM}){_RANGE_TAIL}")
_UNKNOWN_PAIR_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{3,5})[/\-]?(USDT|USD)(?![A-Z0-9])")
_LEFTOVER_NUM_RE = re.compile(rf"(?<![\d.]){_NUM}")

_CENT = Decimal("0.01")
_DIRECTION_WORDS = {"BUY": "BUY", "LONG": "BUY", "SELL": "SELL", "SHORT": "SELL"}
_LABELS = {
    "entry": "entry",
    "stop_loss": "stop-loss",
    "lot_size": "lot size",
}


def _normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text)
    t = t.replace("–", "-").replace("—", "-").replace("−", "-")
    t = t.upper()
    # Drop emojis and any other symbol we do not use as syntax.
    return re.sub(r"[^A-Z0-9.,:@/\-=#()\s]", " ", t)


def _fmt(d: Decimal) -> str:
    """Human-readable number for messages (no exponent, keeps given precision)."""
    return f"{d:,f}" if d >= 1000 else f"{d:f}"


def _decimals(d: Decimal) -> int:
    exp = d.as_tuple().exponent
    return -exp if isinstance(exp, int) and exp < 0 else 0


class _Parser:
    def __init__(self, text: str) -> None:
        self.chars = list(_normalize(text))
        self.errors: list[Issue] = []
        self.warnings: list[Issue] = []
        self.notes: list[Issue] = []
        self.ambiguous_fields: set[str] = set()

    # -- helpers -------------------------------------------------------------

    @property
    def text(self) -> str:
        return "".join(self.chars)

    def _mask(self, start: int, end: int) -> None:
        self.chars[start:end] = " " * (end - start)

    def _matches(self, pattern: re.Pattern[str]) -> list[re.Match[str]]:
        found = list(pattern.finditer(self.text))
        for m in found:
            self._mask(m.start(), m.end())
        return found

    def _error(self, code: str, message: str, field: str | None = None) -> None:
        self.errors.append(Issue(code=code, message=message, field=field))

    def _warn(self, code: str, message: str, field: str | None = None) -> None:
        self.warnings.append(Issue(code=code, message=message, field=field))

    def _note(self, code: str, message: str, field: str | None = None) -> None:
        self.notes.append(Issue(code=code, message=message, field=field))

    def _absent(self, field: str) -> bool:
        """True if no error was already reported for this field."""
        return field not in self.ambiguous_fields and not any(
            e.code == f"conflicting_{field}" for e in self.errors
        )

    def _number(self, raw: str, field: str) -> Decimal | None:
        raw = raw.rstrip(",")
        if "," in raw and not _THOUSANDS.match(raw):
            self.ambiguous_fields.add(field)
            self._error(
                "ambiguous_number",
                f"Can't read '{raw}' as a number: the comma is not a thousands "
                "separator. Use a dot for decimals (e.g. 1.0845).",
                field,
            )
            return None
        return Decimal(raw.replace(",", ""))

    def _one(self, values: list[Decimal], field: str) -> Decimal | None:
        unique = list(dict.fromkeys(values))
        if len(unique) > 1:
            listed = ", ".join(_fmt(v) for v in unique)
            self._error(
                f"conflicting_{field}",
                f"Found different {_LABELS[field]} values ({listed}). Keep only one.",
                field,
            )
            return None
        return unique[0] if unique else None

    # -- extraction ----------------------------------------------------------

    def _instrument(self) -> Instrument | None:
        hits = find_instruments(self.text)
        for _, start, end in hits:
            self._mask(start, end)
        symbols = list(dict.fromkeys(inst.symbol for inst, _, _ in hits))
        if len(symbols) > 1:
            self._error(
                "conflicting_instrument",
                f"Found more than one instrument ({', '.join(symbols)}). "
                "A signal must be for exactly one.",
                "instrument",
            )
            return None
        if symbols:
            return next(inst for inst, _, _ in hits if inst.symbol == symbols[0])

        supported = ", ".join(i.symbol for i in INSTRUMENTS)
        not_yet = find_not_supported(self.text)
        if not_yet:
            for _, start, end in not_yet:
                self._mask(start, end)
            symbol = not_yet[0][0]
            self._error(
                "instrument_not_supported_yet",
                f"{symbol} ({NOT_SUPPORTED_YET[symbol][0]}) is not supported yet. "
                f"Supported: {supported}.",
                "instrument",
            )
            return None
        unknown = _UNKNOWN_PAIR_RE.search(self.text)
        if unknown:
            self._error(
                "unsupported_instrument",
                f"Instrument '{unknown.group(0)}' is not supported. Supported: {supported}.",
                "instrument",
            )
        else:
            self._error(
                "missing_instrument",
                f"No supported instrument found. Supported: {supported}.",
                "instrument",
            )
        return None

    def _direction_and_type(self) -> tuple[str | None, str | None, int | None]:
        pending = self._matches(_PENDING_RE)
        plain = self._matches(_PLAIN_RE)
        self._matches(_MARKET_RE)

        directions = list(
            dict.fromkeys(
                [m.group(1) for m in pending] + [_DIRECTION_WORDS[m.group(1)] for m in plain]
            )
        )
        first = min((m for m in pending + plain), key=lambda m: m.start(), default=None)
        phrase_end = first.end() if first else None

        if len(directions) > 1:
            self._error(
                "conflicting_direction",
                "The signal mentions both BUY and SELL. Keep only one direction.",
                "direction",
            )
            return None, None, phrase_end
        if not directions:
            self._error(
                "missing_direction",
                "No direction found. Say BUY or SELL (optionally STOP or LIMIT).",
                "direction",
            )
            return None, None, None

        direction = directions[0]
        types = list(dict.fromkeys(f"{m.group(1)}_{m.group(2)}" for m in pending))
        if len(types) > 1:
            self._error(
                "conflicting_order_type",
                f"Found more than one order type ({', '.join(t.replace('_', ' ') for t in types)}).",
                "order_type",
            )
            return direction, None, phrase_end
        if types:
            return direction, types[0], phrase_end
        # No STOP/LIMIT: a MARKET order. The note depends on whether an entry is stated,
        # so it is added in run().
        return direction, "MARKET", phrase_end

    def _stop_loss(self) -> Decimal | None:
        values = [
            v for m in self._matches(_SL_RE) if (v := self._number(m.group(1), "stop_loss"))
            is not None
        ]
        return self._one(values, "stop_loss")

    def _take_profits(self) -> list[Decimal]:
        found: list[tuple[int | None, Decimal]] = []
        for m in self._matches(_TP_RE):
            value = self._number(m.group(2), "take_profits")
            if value is not None:
                found.append((int(m.group(1)) if m.group(1) else None, value))

        by_index: dict[int, Decimal] = {}
        for idx, value in found:
            if idx is None:
                continue
            if idx in by_index and by_index[idx] != value:
                self._error(
                    "conflicting_take_profit",
                    f"TP{idx} is given twice with different values "
                    f"({_fmt(by_index[idx])}, {_fmt(value)}).",
                    "take_profits",
                )
                return []
            by_index[idx] = value

        if found and all(idx is not None for idx, _ in found):
            ordered = [by_index[i] for i in sorted(by_index)]
        else:
            ordered = [value for _, value in found]
        return list(dict.fromkeys(ordered))

    def _lot_size(self) -> Decimal | None:
        matches = self._matches(_LOT_PREFIX_RE) + self._matches(_LOT_SUFFIX_RE)
        values = [
            v for m in matches if (v := self._number(m.group(1), "lot_size")) is not None
        ]
        return self._one(values, "lot_size")

    def _entry_items(
        self, matches: list[re.Match[str]]
    ) -> list[tuple[Decimal, Decimal | None]]:
        items: list[tuple[Decimal, Decimal | None]] = []
        for m in matches:
            low = self._number(m.group(1), "entry")
            high = self._number(m.group(2), "entry") if m.group(2) else None
            if low is None or (m.group(2) and high is None):
                continue
            if high is not None and high == low:
                high = None
            items.append((low, high))
        return list(dict.fromkeys(items))

    def _entry(
        self, phrase_end: int | None
    ) -> tuple[Decimal | None, list[Decimal] | None]:
        items = self._entry_items(self._matches(_ENTRY_RE))

        if not items and phrase_end is not None:
            m = _ADJACENT_ENTRY_RE.match(self.text, phrase_end)
            if m:
                self._mask(m.start(), m.end())
                items = self._entry_items([m])
                if items:
                    self._note(
                        "entry_from_position",
                        "No 'entry' label found; the number right after the order "
                        "type was read as the entry.",
                        "entry",
                    )

        if len(items) > 1:
            listed = ", ".join(
                _fmt(lo) if hi is None else f"{_fmt(lo)}-{_fmt(hi)}" for lo, hi in items
            )
            self._error(
                "conflicting_entry",
                f"Found different entry values ({listed}). Keep only one.",
                "entry",
            )
            return None, None
        if not items:
            return None, None

        low, high = items[0]
        if high is None:
            return low, None
        bounds = sorted([low, high])
        self._warn(
            "entry_range",
            f"Entry is given as a range ({_fmt(bounds[0])} to {_fmt(bounds[1])}). "
            "Confirm a single entry price; risk is not calculated from a range.",
            "entry",
        )
        return None, bounds

    # -- main ----------------------------------------------------------------

    def run(self) -> ParsedSignal:
        instrument = self._instrument()
        direction, order_type, phrase_end = self._direction_and_type()
        stop_loss = self._stop_loss()
        tp_prices = self._take_profits()
        lot_size = self._lot_size()
        entry, entry_range = self._entry(phrase_end)

        leftovers = [m.group(0).rstrip(",") for m in _LEFTOVER_NUM_RE.finditer(self.text)]
        if leftovers:
            self._warn(
                "ignored_numbers",
                f"These numbers were not understood and were ignored: {', '.join(leftovers)}. "
                "Label them (Entry, SL, TP, Lot) if they matter.",
            )

        # Entry: a MARKET order without a price is valid; it enters at the live price.
        entry_source = None
        if entry is not None or entry_range is not None:
            entry_source = "stated"
            if order_type == "MARKET":
                self._note(
                    "market_order_assumed",
                    "No STOP or LIMIT given, so this is read as a MARKET order. The stated "
                    "entry will be compared with the live price when analysed.",
                    "order_type",
                )
        elif order_type == "MARKET" and self._absent("entry"):
            entry_source = "market_pending"
            self._note(
                "market_entry_pending",
                "Market order: entry will be the live market price when analysed.",
                "entry",
            )
        elif self._absent("entry"):
            # Skip when the value was present but unreadable or conflicting, since that
            # already produced a more specific error.
            message = "No entry price found."
            if order_type in ("BUY_STOP", "SELL_STOP", "BUY_LIMIT", "SELL_LIMIT"):
                message = f"No entry price found. A {order_type.replace('_', ' ')} order needs one."
            self._error("missing_entry", message, "entry")
        if stop_loss is None and self._absent("stop_loss"):
            self._error(
                "missing_stop_loss",
                "No stop-loss found. A signal without a stop-loss cannot be assessed.",
                "stop_loss",
            )
        if lot_size is None and self._absent("lot_size"):
            self._warn(
                "missing_lot_size",
                "No lot size found, so dollar risk and reward can't be calculated.",
                "lot_size",
            )
        if not tp_prices and "take_profits" not in self.ambiguous_fields:
            self._note(
                "missing_take_profit",
                "No take-profit given. You'll choose your own exit; the analysis will show "
                "the odds and profit at a range of exit levels.",
                "take_profits",
            )

        # Value checks.
        if lot_size is not None and lot_size <= 0:
            self._error("invalid_lot_size", "Lot size must be greater than 0.", "lot_size")
            lot_size = None
        prices = [p for p in [entry, stop_loss, *(entry_range or []), *tp_prices] if p is not None]
        if any(p <= 0 for p in prices):
            self._error("invalid_price", "Prices must be greater than 0.")
        if instrument and any(_decimals(p) > instrument.price_decimals for p in prices):
            self._warn(
                "extra_decimals",
                f"Some prices have more decimal places than {instrument.symbol} normally "
                f"uses ({instrument.price_decimals}). Check for typos.",
            )

        signal = ParsedSignal(
            direction=direction,
            order_type=order_type,
            instrument=(
                InstrumentInfo(
                    symbol=instrument.symbol,
                    display_name=instrument.display_name,
                    price_decimals=instrument.price_decimals,
                    contract_size=instrument.contract_size,
                    contract_size_assumed=instrument.contract_size_assumed,
                    contract_size_source=instrument.contract_size_source,
                )
                if instrument
                else None
            ),
            lot_size=lot_size,
            entry=entry,
            entry_source=entry_source,
            entry_range=entry_range,
            stop_loss=stop_loss,
            take_profits=[TakeProfit(index=i, price=tp) for i, tp in enumerate(tp_prices, 1)],
            errors=self.errors,
            warnings=self.warnings,
            notes=self.notes,
        )
        return _evaluate(signal)


# -- price-dependent checks (shared by parsing and resolve_market_entry) -------------

_SIDE_CODES = {"stop_loss_equals_entry", "stop_loss_wrong_side", "take_profit_wrong_side"}


def _evaluate(s: ParsedSignal) -> ParsedSignal:
    """Run the SL/TP side checks and compute risk/reward, given whatever entry is known.

    Pure and idempotent: earlier side-check errors are replaced, not duplicated. For a
    market_pending signal without a resolved price, the checks are skipped and all
    risk/reward figures stay null.
    """
    errors = [e for e in s.errors if e.code not in _SIDE_CODES]
    direction, entry, sl = s.direction, s.entry, s.stop_loss
    live = s.entry_source == "market_pending"
    price_name = "the live price" if live else "the entry"

    if entry is not None:
        low = high = entry
    elif s.entry_range:
        low, high = s.entry_range
    else:
        low = high = None

    sl_ok = False
    if direction and sl is not None and low is not None and high is not None:
        if entry is not None and sl == entry:
            errors.append(
                Issue(
                    code="stop_loss_equals_entry",
                    message=f"Stop-loss equals {price_name} ({_fmt(entry)}).",
                    field="stop_loss",
                )
            )
        elif direction == "SELL" and sl <= high:
            message = (
                f"SL {_fmt(sl)} is below the live price {_fmt(high)} for a SELL; "
                "a SELL needs its stop-loss above the price."
                if live
                else f"For a SELL, the stop-loss ({_fmt(sl)}) must be above the entry ({_fmt(high)})."
            )
            errors.append(Issue(code="stop_loss_wrong_side", message=message, field="stop_loss"))
        elif direction == "BUY" and sl >= low:
            message = (
                f"SL {_fmt(sl)} is above the live price {_fmt(low)} for a BUY; "
                "a BUY needs its stop-loss below the price."
                if live
                else f"For a BUY, the stop-loss ({_fmt(sl)}) must be below the entry ({_fmt(low)})."
            )
            errors.append(Issue(code="stop_loss_wrong_side", message=message, field="stop_loss"))
        else:
            sl_ok = True

    size = (
        s.lot_size * s.instrument.contract_size
        if s.lot_size is not None and s.instrument is not None
        else None
    )
    risk_points = risk_usd = None
    if sl_ok and entry is not None and sl is not None:
        risk_points = abs(entry - sl)
        if size is not None:
            risk_usd = (risk_points * size).quantize(_CENT, ROUND_HALF_UP)

    take_profits: list[TakeProfit] = []
    for tp in s.take_profits:
        tp_ok = True
        if direction and low is not None and high is not None:
            if direction == "SELL" and tp.price >= low:
                tp_ok = False
                errors.append(
                    Issue(
                        code="take_profit_wrong_side",
                        message=f"For a SELL, TP{tp.index} ({_fmt(tp.price)}) must be below "
                        f"{price_name} ({_fmt(low)}).",
                        field="take_profits",
                    )
                )
            elif direction == "BUY" and tp.price <= high:
                tp_ok = False
                errors.append(
                    Issue(
                        code="take_profit_wrong_side",
                        message=f"For a BUY, TP{tp.index} ({_fmt(tp.price)}) must be above "
                        f"{price_name} ({_fmt(high)}).",
                        field="take_profits",
                    )
                )
        reward_points = reward_usd = rr = None
        if tp_ok and entry is not None and direction:
            reward_points = abs(tp.price - entry)
            if size is not None:
                reward_usd = (reward_points * size).quantize(_CENT, ROUND_HALF_UP)
            if risk_points:
                rr = (reward_points / risk_points).quantize(_CENT, ROUND_HALF_UP)
        take_profits.append(
            TakeProfit(
                index=tp.index,
                price=tp.price,
                reward_points=reward_points,
                reward_usd=reward_usd,
                risk_reward=rr,
            )
        )

    has_entry = entry is not None or (live and s.entry_range is None)
    complete = (
        not errors
        and has_entry
        and None not in (direction, s.order_type, s.instrument, sl, s.lot_size)
    )
    return s.model_copy(
        update={
            "errors": errors,
            "risk_points": risk_points,
            "risk_usd": risk_usd,
            "take_profits": take_profits,
            "complete": complete,
        }
    )


def parse_signal(text: str) -> ParsedSignal:
    """Parse free-text signal into structured fields. Never raises on bad input."""
    return _Parser(text).run()


def resolve_market_entry(parsed: ParsedSignal, live_price: Decimal) -> ParsedSignal:
    """Fill a market_pending signal's entry with a live price and re-run the checks.

    Pure: no network access; the caller supplies the price. Returns a new model with
    entry and entry_resolved_price set, entry_source still "market_pending", risk and
    reward recalculated, and SL/TP side errors added if the price makes them invalid.
    """
    if parsed.entry_source != "market_pending":
        raise ValueError("resolve_market_entry only applies to market_pending signals")
    price = Decimal(live_price)
    if not price.is_finite() or price <= 0:
        raise ValueError(f"live price must be a positive number, got {live_price!r}")
    return _evaluate(
        parsed.model_copy(update={"entry": price, "entry_resolved_price": price})
    )
