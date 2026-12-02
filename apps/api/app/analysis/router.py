from typing import Literal

from fastapi import APIRouter
from pydantic import Field

from app.analysis.models import AnalysisReport
from app.analysis.service import analyze_text
from app.market.router import ServiceDep
from app.market.timeframes import Timeframe
from app.odds.config import DEFAULT_ODDS_CONFIG
from app.signals.router import ParseRequest

router = APIRouter(prefix="/signals", tags=["analysis"])


class AnalyzeRequest(ParseRequest):
    # Timeframe replayed for the odds (Step 5). Default H1.
    timeframe: Literal["M15", "H1", "H4"] = "H1"
    # Most bars a simulated trade stays open; default per timeframe (see OddsConfig).
    horizon_bars: int | None = Field(default=None, ge=1, le=DEFAULT_ODDS_CONFIG.max_horizon_bars)


@router.post("/analyze", response_model=AnalysisReport)
def analyze(request: AnalyzeRequest, market: ServiceDep) -> AnalysisReport:
    """Parse, then (if the signal is usable) fetch live data, run the setup checks and
    replay history for the odds and suggestions. Stores nothing.

    Odds are historical hit rates of similar setups, never a prediction.
    """
    return analyze_text(
        request.text,
        market,
        timeframe=Timeframe(request.timeframe),
        horizon_bars=request.horizon_bars,
    )
