"""Setup checks: factual, per-aspect statements about a signal versus the market.

Each check has a status (good / caution / bad / info), a plain-language message and
the numbers behind it. Checks are deliberately NOT combined into a score, and none
of them is a probability.
"""

import math
from dataclasses import dataclass

import pandas as pd

from app.analysis.config import AnalysisConfig
from app.analysis.models import CheckOut
from app.analysis.structure import Level, Pivot, TrendResult, fmt
from app.market.timeframes import Timeframe
from app.signals.models import ParsedSignal

_PENDING_RULES = {
    # order type: (entry must be ... the live price, explanation)
    "BUY_STOP": ("above", "waits for price to rise to it"),
    "SELL_STOP": ("below", "waits for price to fall to it"),
    "BUY_LIMIT": ("below", "waits for price to dip to it"),
    "SELL_LIMIT": ("above", "waits for price to rally to it"),
}
_OPPOSITE = {"BUY_STOP": "BUY LIMIT", "SELL_STOP": "SELL LIMIT", "BUY_LIMIT": "BUY STOP", "SELL_LIMIT": "SELL STOP"}
_SIDE_ERRORS = {"stop_loss_wrong_side", "take_profit_wrong_side", "stop_loss_equals_entry"}


def num(x) -> float | None:
    """Float for JSON, or None for missing/NaN."""
    if x is None:
        return None
    v = float(x)
    return None if math.isnan(v) or math.isinf(v) else round(v, 8)


@dataclass(frozen=True)
class SetupContext:
    signal: ParsedSignal  # entry already resolved for market orders
    live_price: float
    reference_atr: float  # NaN if not enough data
    reference_indicators: pd.Series  # last closed candle of the reference timeframe
    trends: dict[Timeframe, TrendResult]
    reference_pivots: list[Pivot]  # confirmed, within the level lookback
    levels: list[Level]
    decimals: int
    cfg: AnalysisConfig


def _label(order_type: str) -> str:
    return order_type.replace("_", " ")


class _Checks:
    def __init__(self, ctx: SetupContext) -> None:
        self.ctx = ctx
        s = ctx.signal
        self.direction = s.direction
        self.entry = float(s.entry)
        self.sl = float(s.stop_loss)
        self.price = ctx.live_price
        self.atr = ctx.reference_atr
        self.has_atr = not math.isnan(self.atr) and self.atr > 0
        self.cfg = ctx.cfg
        self.ref = ctx.cfg.reference_timeframe.value

    def f(self, v: float) -> str:
        return fmt(v, self.ctx.decimals)

    def in_atr(self, distance: float) -> float | None:
        return distance / self.atr if self.has_atr else None

    # -- 1. order validity -------------------------------------------------------------

    def order_validity(self) -> CheckOut:
        s, ot, p, e = self.ctx.signal, self.ctx.signal.order_type, self.price, self.entry
        data = {"order_type": ot, "entry": num(e), "live_price": num(p)}
        title = "Order vs live price"

        if ot == "MARKET":
            side_errors = [x.message for x in s.errors if x.code in _SIDE_ERRORS]
            if s.entry_source == "market_pending":
                data["entry_source"] = "market_pending"
                if side_errors:
                    return CheckOut(
                        id="order_validity", title=title, status="bad",
                        message=" ".join(side_errors), data=data,
                    )
                return CheckOut(
                    id="order_validity", title=title, status="info",
                    message=f"Market order: entry is the live price {self.f(p)}.", data=data,
                )
            gap = abs(e - p)
            gap_atr = self.in_atr(gap)
            data.update(gap=num(gap), gap_atr=num(gap_atr))
            if gap_atr is not None and gap_atr > self.cfg.market_stated_far_atr:
                return CheckOut(
                    id="order_validity", title=title, status="caution",
                    message=(
                        f"Stated entry {self.f(e)} is {gap_atr:.2f} {self.ref} ATR from the live "
                        f"price {self.f(p)}. A market order fills at the live price, not at the "
                        "stated entry, so the risk figures would differ."
                    ),
                    data=data,
                )
            return CheckOut(
                id="order_validity", title=title, status="good",
                message=f"Stated entry {self.f(e)} is close to the live price {self.f(p)}.",
                data=data,
            )

        must_be, meaning = _PENDING_RULES[ot]
        relation = "above" if e > p else "below" if e < p else "at"
        data["entry_vs_price"] = relation
        if relation == "at":
            return CheckOut(
                id="order_validity", title=title, status="caution",
                message=f"Entry {self.f(e)} equals the live price; the order would trigger immediately.",
                data=data,
            )
        if relation == must_be:
            return CheckOut(
                id="order_validity", title=title, status="good",
                message=(
                    f"{_label(ot)} at {self.f(e)} is {relation} the live price {self.f(p)}: "
                    f"valid, it {meaning}."
                ),
                data=data,
            )
        return CheckOut(
            id="order_validity", title=title, status="bad",
            message=(
                f"A {_label(ot)} must be {must_be} the current price, but entry {self.f(e)} is "
                f"{relation} the live price {self.f(p)}. A broker would reject it or fill it "
                f"immediately. Did the signal mean {_OPPOSITE[ot]}?"
            ),
            data=data,
        )

    # -- 2. entry distance ------------------------------------------------------------------

    def entry_distance(self) -> CheckOut:
        gap = abs(self.entry - self.price)
        gap_atr = self.in_atr(gap)
        pct = gap / self.price * 100
        data = {
            "points": num(gap),
            "percent": num(pct),
            "atr": num(gap_atr),
            "reference_atr": num(self.atr) if self.has_atr else None,
        }
        title = "Entry distance from price"
        if self.ctx.signal.entry_source == "market_pending":
            return CheckOut(
                id="entry_distance", title=title, status="info",
                message="Market order: the entry is the live price (distance 0).", data=data,
            )
        atr_txt = f", {gap_atr:.2f} {self.ref} ATR" if gap_atr is not None else ""
        base = f"Entry is {self.f(gap)} points ({pct:.2f}%{atr_txt}) from the live price."
        if (
            self.ctx.signal.order_type != "MARKET"
            and gap_atr is not None
            and gap_atr > self.cfg.pending_far_atr
        ):
            return CheckOut(
                id="entry_distance", title=title, status="caution",
                message=base + f" That is far (over {self.cfg.pending_far_atr:g} ATR): it may take "
                "a long time to trigger, or never trigger.",
                data=data,
            )
        return CheckOut(id="entry_distance", title=title, status="info", message=base, data=data)

    # -- 3. trend alignment -----------------------------------------------------------------

    def trend_alignment(self) -> CheckOut:
        per_tf: dict[str, str] = {}
        for tf, t in self.ctx.trends.items():
            if t.direction == "insufficient_data":
                per_tf[tf.value] = "n/a"
            elif t.direction == "sideways":
                per_tf[tf.value] = "neutral"
            elif (t.direction == "up") == (self.direction == "BUY"):
                per_tf[tf.value] = "with"
            else:
                per_tf[tf.value] = "against"
        higher = [v for k, v in per_tf.items() if k in ("H1", "H4", "D1")]
        against, with_ = higher.count("against"), higher.count("with")

        def listing(kind: str) -> str:
            return ", ".join(
                f"{tf} ({self.ctx.trends[Timeframe(tf)].direction})"
                for tf, v in per_tf.items() if v == kind
            )

        parts = [f"{kind} the trend on {listing(kind)}" for kind in ("with", "against") if listing(kind)]
        if listing("neutral"):
            parts.append(f"neutral on {listing('neutral')}")
        if listing("n/a"):
            parts.append(f"not enough data on {listing('n/a')}")
        message = f"{self.direction} is " + "; ".join(parts) + "."
        if against >= 2:
            status = "caution"
        elif with_ >= 2 and against == 0:
            status = "good"
        else:
            status = "info"
        return CheckOut(
            id="trend_alignment", title="Direction vs trend", status=status, message=message,
            data={"alignment": per_tf, "trends": {tf.value: t.direction for tf, t in self.ctx.trends.items()}},
        )

    # -- 4. stop-loss distance --------------------------------------------------------------

    def sl_distance(self) -> CheckOut:
        dist = abs(self.entry - self.sl)
        sl_atr = self.in_atr(dist)
        data = {"points": num(dist), "atr": num(sl_atr), "reference_atr": num(self.atr)}
        title = "Stop-loss distance"
        if sl_atr is None:
            return CheckOut(
                id="sl_distance", title=title, status="info",
                message=f"SL is {self.f(dist)} points away; not enough data for ATR.", data=data,
            )
        base = f"SL is {self.f(dist)} points away = {sl_atr:.2f} {self.ref} ATR ({self.f(self.atr)})."
        if sl_atr < self.cfg.sl_tight_atr:
            return CheckOut(
                id="sl_distance", title=title, status="caution",
                message=base + f" Tight: under {self.cfg.sl_tight_atr:g} ATR is within normal "
                f"{self.ref} noise.",
                data=data,
            )
        if sl_atr > self.cfg.sl_wide_atr:
            return CheckOut(
                id="sl_distance", title=title, status="caution",
                message=base + f" Wide: over {self.cfg.sl_wide_atr:g} ATR.", data=data,
            )
        return CheckOut(
            id="sl_distance", title=title, status="good",
            message=base + f" Within {self.cfg.sl_tight_atr:g}-{self.cfg.sl_wide_atr:g} ATR.",
            data=data,
        )

    # -- 5. stop-loss placement vs structure ---------------------------------------------

    def sl_placement(self) -> CheckOut:
        sell = self.direction == "SELL"
        e, sl = self.entry, self.sl
        swing_kind = "high" if sell else "low"
        swings = [p.price for p in self.ctx.reference_pivots if p.kind == swing_kind]
        lvls = [lv.price for lv in self.ctx.levels]
        if sell:
            candidates = [x for x in swings + lvls if x > e]
            nearest = min(candidates) if candidates else None
        else:
            candidates = [x for x in swings + lvls if x < e]
            nearest = max(candidates) if candidates else None
        name = "swing high/resistance" if sell else "swing low/support"
        dist_atr = self.in_atr(abs(e - sl))
        data = {"nearest_structure": num(nearest), "sl": num(sl), "sl_atr": num(dist_atr)}
        title = "Stop-loss vs structure"

        if not self.has_atr:
            return CheckOut(
                id="sl_placement", title=title, status="info",
                message="Not enough data to judge the SL against structure.", data=data,
            )
        tight = dist_atr is not None and dist_atr < self.cfg.sl_tight_atr
        if nearest is None:
            msg = f"No {name} found on the {'upside' if sell else 'downside'} of the entry."
            if tight:
                return CheckOut(
                    id="sl_placement", title=title, status="bad",
                    message=msg + f" The SL is inside the noise ({dist_atr:.2f} ATR) with nothing protecting it.",
                    data=data,
                )
            return CheckOut(
                id="sl_placement", title=title, status="info",
                message=msg + f" The SL relies on distance alone ({dist_atr:.2f} ATR).", data=data,
            )

        protected = nearest < sl if sell else nearest > sl
        if protected:
            buffer_atr = abs(sl - nearest) / self.atr
            data["buffer_atr"] = num(buffer_atr)
            where = "above" if sell else "below"
            if buffer_atr < self.cfg.sl_min_buffer_atr:
                return CheckOut(
                    id="sl_placement", title=title, status="caution",
                    message=f"SL {self.f(sl)} is only {buffer_atr:.2f} ATR {where} the {name} at "
                    f"{self.f(nearest)}: a wick through that level could reach it.",
                    data=data,
                )
            return CheckOut(
                id="sl_placement", title=title, status="good",
                message=f"SL {self.f(sl)} sits {buffer_atr:.2f} ATR {where} the {name} at {self.f(nearest)}.",
                data=data,
            )
        in_front = "below" if sell else "above"
        if tight:
            return CheckOut(
                id="sl_placement", title=title, status="bad",
                message=f"SL {self.f(sl)} is inside the noise: {dist_atr:.2f} ATR from entry and "
                f"{in_front} the {name} at {self.f(nearest)}, so ordinary swings can hit it.",
                data=data,
            )
        return CheckOut(
            id="sl_placement", title=title, status="caution",
            message=f"SL {self.f(sl)} is {in_front} the {name} at {self.f(nearest)}: price can "
            "reach that level and stop the trade out before turning.",
            data=data,
        )

    # -- 6. obstacles toward the target ------------------------------------------------------

    def obstacles(self) -> CheckOut:
        sell = self.direction == "SELL"
        e = self.entry
        kind = "support" if sell else "resistance"
        tps = [float(tp.price) for tp in self.ctx.signal.take_profits]
        on_path = [lv for lv in self.ctx.levels if (lv.price < e if sell else lv.price > e)]
        on_path.sort(key=lambda lv: abs(lv.price - e))
        title = f"{kind.capitalize()} toward the target"

        if tps:
            tp1 = tps[0]
            blocking = [lv for lv in on_path if (tp1 < lv.price < e if sell else e < lv.price < tp1)]
            limit_txt = f"between entry and TP1 {self.f(tp1)}"
        else:
            if not self.has_atr:
                return CheckOut(
                    id="obstacles", title=title, status="info",
                    message="Not enough data to look for levels.", data={},
                )
            reach = self.cfg.obstacle_atr * self.atr
            blocking = [lv for lv in on_path if abs(lv.price - e) <= reach]
            limit_txt = f"within {self.cfg.obstacle_atr:g} ATR of the entry"

        def describe(lv: Level) -> str:
            d = abs(lv.price - e)
            atr_txt = f", {d / self.atr:.2f} ATR" if self.has_atr else ""
            return f"{self.f(lv.price)} ({lv.touches} touch{'es' if lv.touches != 1 else ''}{atr_txt} away)"

        data = {
            "levels": [
                {"price": num(lv.price), "touches": lv.touches, "distance_atr": num(self.in_atr(abs(lv.price - e)))}
                for lv in blocking
            ],
            "nearest_on_path": num(on_path[0].price) if on_path else None,
        }
        if blocking:
            return CheckOut(
                id="obstacles", title=title, status="caution",
                message=f"{kind.capitalize()} {limit_txt}: " + "; ".join(describe(lv) for lv in blocking)
                + ". Price often stalls or reverses at such levels.",
                data=data,
            )
        return CheckOut(
            id="obstacles", title=title, status="good",
            message=f"No {kind} level {limit_txt}.", data=data,
        )

    # -- 7. momentum and 8. volatility (descriptive) -------------------------------------

    def momentum(self) -> CheckOut:
        ind = self.ctx.reference_indicators
        rsi_v, hist = num(ind.get("rsi")), num(ind.get("macd_hist"))
        prev_hist = num(ind.get("macd_hist_prev"))
        parts = []
        if rsi_v is not None:
            zone = (
                "overbought zone" if rsi_v >= self.cfg.rsi_overbought
                else "oversold zone" if rsi_v <= self.cfg.rsi_oversold
                else "neutral zone"
            )
            parts.append(f"RSI {rsi_v:.1f} ({zone})")
        if hist is not None:
            side = "above" if hist > 0 else "below" if hist < 0 else "at"
            trend = ""
            if prev_hist is not None:
                trend = ", rising" if hist > prev_hist else ", falling" if hist < prev_hist else ", flat"
            parts.append(f"MACD {side} its signal line{trend}")
        message = (f"{self.ref}: " + "; ".join(parts) + ".") if parts else "Not enough data."
        return CheckOut(
            id="momentum", title="Momentum", status="info", message=message,
            data={"rsi": rsi_v, "macd_hist": hist, "macd_hist_prev": prev_hist},
        )

    def volatility(self) -> CheckOut:
        ind = self.ctx.reference_indicators
        pb, vol = num(ind.get("bb_percent_b")), num(ind.get("volume_ratio"))
        parts = []
        if self.has_atr:
            parts.append(f"ATR {self.f(self.atr)} ({self.atr / self.price * 100:.2f}% of price)")
        if pb is not None:
            pos = (
                "above the upper band" if pb > 1 else "below the lower band" if pb < 0
                else "near the upper band" if pb >= 0.8 else "near the lower band" if pb <= 0.2
                else "inside the bands"
            )
            parts.append(f"close {pos} (%B {pb:.2f})")
        if vol is not None:
            level = (
                "high" if vol >= self.cfg.volume_high_ratio
                else "low" if vol <= self.cfg.volume_low_ratio else "normal"
            )
            parts.append(f"volume {vol:.2f}x its 20-candle average ({level})")
        elif parts:
            parts.append("no volume data from this source")
        message = (f"{self.ref}: " + "; ".join(parts) + ".") if parts else "Not enough data."
        return CheckOut(
            id="volatility", title="Volatility and volume", status="info", message=message,
            data={"atr": num(self.atr), "bb_percent_b": pb, "volume_ratio": vol},
        )

    # -- 9. risk in dollars ---------------------------------------------------------------

    def risk(self) -> CheckOut:
        s = self.ctx.signal
        inst = s.instrument
        data = {
            "risk_points": num(s.risk_points),
            "risk_usd": num(s.risk_usd),
            "lot_size": num(s.lot_size),
            "contract_size": num(inst.contract_size) if inst else None,
            "contract_size_assumed": inst.contract_size_assumed if inst else None,
        }
        if s.risk_usd is None:
            reason = "no lot size was given" if s.lot_size is None else "the SL is on the wrong side"
            return CheckOut(
                id="risk", title="Risk in dollars", status="caution",
                message=f"Dollar risk can't be calculated: {reason}.", data=data,
            )
        assumed = ""
        if inst and inst.contract_size_assumed:
            size = float(inst.contract_size)
            unit = "unit" if size == 1 else "units"
            assumed = (
                f" Assumes 1 lot = {fmt(size, 0)} {unit} of {inst.symbol} (an assumed default; "
                "check your broker's contract specification)."
            )
        return CheckOut(
            id="risk", title="Risk in dollars", status="info",
            message=f"Risk is ${float(s.risk_usd):,.2f} at {fmt(float(s.lot_size), 2)} lot "
            f"({self.f(float(s.risk_points))} points).{assumed}",
            data=data,
        )


def run_checks(ctx: SetupContext) -> list[CheckOut]:
    c = _Checks(ctx)
    return [
        c.order_validity(),
        c.entry_distance(),
        c.trend_alignment(),
        c.sl_distance(),
        c.sl_placement(),
        c.obstacles(),
        c.momentum(),
        c.volatility(),
        c.risk(),
    ]
