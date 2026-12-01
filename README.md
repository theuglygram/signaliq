# SignalIQ

A personal web tool for analysing trading signals. Paste a signal (for example
`Sell Stop, 0.5 lots, BTC/USD, entry 58000, SL 59400`) and SignalIQ reviews market
data and trends to estimate how likely the trade is to hit take-profit before
stop-loss, and the expected profit/loss in dollars.

SignalIQ is analysis only. It never executes trades and never connects to a
trading account.

## Layout

- `apps/api` - FastAPI backend (Python 3.12)
- `apps/web` - Next.js frontend (not built yet)
- `docs` - project notes
- `scripts` - helper scripts

## Backend quick start (PowerShell)

```powershell
cd apps/api
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest
uvicorn app.main:app --reload --port 8000
```

Then open http://localhost:8000/health.

See `CLAUDE.md` for rules, build order and more commands.
