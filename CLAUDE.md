# SignalIQ

## Product

SignalIQ is a personal web tool. The user pastes a trading signal (e.g.
"Sell Stop, 0.5 lots, BTC/USD, entry 58000, SL 59400"), and it analyses market
data and trends and reports how likely the trade is to reach take-profit before
stop-loss and the expected profit/loss in dollars.

Instruments: BTC, ETH, EURUSD, gold, silver.

It never executes trades and never connects to a trading account.

## Rules

- Never use fabricated data as if it were live market data.
- Never present unvalidated estimates as reliable probabilities.
- Never auto-trade.
- Keep secrets out of git (`.env` and `.env.local` are ignored; commit only `.env.example`).
- Use Windows PowerShell commands.
- Work incrementally; explain errors and fix them before moving on.

## Stack

- `apps/web`: Next.js + TypeScript + Tailwind
- `apps/api`: FastAPI + Python 3.12 (venv at `apps/api/.venv`)

## Build order

1. Setup (1.1 FastAPI backend, 1.2 web shell)
2. Signal parser
3. BTC market data
4. Core checks
5. Probability by historical replay + TP suggestions
6. Other instruments
7. Polish

## Commands (PowerShell)

### API (`apps/api`)

```powershell
cd apps/api
py -3.12 -m venv .venv                       # first time only
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest                                       # tests
ruff check .                                 # lint
uvicorn app.main:app --reload --port 8000    # start on http://localhost:8000
```

If activation is blocked by execution policy:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

Settings use the `SIGNALIQ_` env prefix; see `apps/api/.env.example`.

### Web (`apps/web`, from Step 1.2)

```powershell
cd apps/web
npm install
npm run lint
npm test
npm run build
npm run dev                                  # start on http://localhost:3000
```
