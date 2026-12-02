from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.market.router import ServiceDep, iso
from app.market.timeframes import Timeframe
from app.odds.config import DEFAULT_ODDS_CONFIG
from app.odds.models import DISCLAIMER
from app.odds.service import replay_candles, validation_for

router = APIRouter(prefix="/odds", tags=["odds"])

ReplayTimeframe = Literal["M15", "H1", "H4"]


class ValidationResponse(BaseModel):
    symbol: str
    timeframe: str
    horizon_bars: int
    available: bool
    reason: str | None = None
    summary: str | None = None
    first_open_at: str | None = None
    last_open_at: str | None = None
    split_open_at: str | None = None
    result: dict | None = None
    disclaimer: str = DISCLAIMER


@router.get("/validation/{symbol}", response_model=ValidationResponse)
def odds_validation(
    symbol: str,
    service: ServiceDep,
    timeframe: Annotated[ReplayTimeframe, Query()] = "H1",
    horizon_bars: Annotated[int | None, Query(ge=1, le=DEFAULT_ODDS_CONFIG.max_horizon_bars)] = None,
) -> ValidationResponse:
    """Walk-forward check of the replay estimates (see app/odds/validation.py)."""
    canonical = service.resolve_symbol(symbol)
    tf = Timeframe(timeframe)
    horizon = horizon_bars or DEFAULT_ODDS_CONFIG.horizon(tf)
    df = replay_candles(service, canonical, tf, DEFAULT_ODDS_CONFIG).frame
    result = validation_for(service, canonical, tf, horizon, df)
    if result is None:
        return ValidationResponse(
            symbol=canonical, timeframe=timeframe, horizon_bars=horizon, available=False,
            reason="Too little history for a walk-forward test.",
        )
    return ValidationResponse(
        symbol=canonical,
        timeframe=timeframe,
        horizon_bars=horizon,
        available=True,
        summary=result.summary_line(),
        first_open_at=iso(result.first_open_time),
        last_open_at=iso(result.last_open_time),
        split_open_at=iso(result.split_open_time),
        result=result.to_dict(),
    )
