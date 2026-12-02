from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, PlainSerializer

# Computed with Decimal (no float artifacts) and sent to clients as JSON numbers.
Num = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]

Direction = Literal["BUY", "SELL"]
# "stated": the signal gives an entry price (or range).
# "market_pending": a MARKET order with no price; entry is the live price at analysis time.
EntrySource = Literal["stated", "market_pending"]
OrderType = Literal["MARKET", "BUY_STOP", "SELL_STOP", "BUY_LIMIT", "SELL_LIMIT"]


class Issue(BaseModel):
    code: str
    message: str
    field: str | None = None


class InstrumentInfo(BaseModel):
    symbol: str
    display_name: str
    price_decimals: int
    contract_size: Num
    contract_size_assumed: bool
    # "default" (assumed) or "override" (from apps/api/instruments.override.json)
    contract_size_source: str = "default"


class TakeProfit(BaseModel):
    index: int
    price: Num
    reward_points: Num | None = None
    reward_usd: Num | None = None
    risk_reward: Num | None = Field(
        default=None, description="Reward divided by risk, e.g. 2.0 means 1:2."
    )


class ParsedSignal(BaseModel):
    direction: Direction | None = None
    order_type: OrderType | None = None
    instrument: InstrumentInfo | None = None
    lot_size: Num | None = None
    entry: Num | None = None
    entry_source: EntrySource | None = None
    entry_resolved_price: Num | None = Field(
        default=None,
        description="Live price used as the entry of a market_pending signal, once resolved.",
    )
    entry_range: list[Num] | None = Field(
        default=None, description="[low, high] when the signal gives an entry range."
    )
    stop_loss: Num | None = None
    take_profits: list[TakeProfit] = Field(default_factory=list)

    risk_points: Num | None = Field(default=None, description="|entry - stop_loss|")
    risk_usd: Num | None = None

    errors: list[Issue] = Field(default_factory=list)
    warnings: list[Issue] = Field(default_factory=list)
    notes: list[Issue] = Field(default_factory=list)
    complete: bool = False
