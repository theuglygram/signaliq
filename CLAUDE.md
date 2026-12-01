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

## Current status

- Done: Step 1 (setup), Step 2 (signal parser + "What I understood" panel).
- Next: Step 3 (BTC market data).
- No market data is fetched yet. Nothing is stored; the parser is stateless.

## API endpoints

| Method | Path             | Purpose                                                      |
| ------ | ---------------- | ------------------------------------------------------------ |
| GET    | `/health`        | `{"status":"ok"}`                                            |
| GET    | `/version`       | App name and version                                         |
| POST   | `/signals/parse` | `{"text": str}` (1-2000 chars, not blank) -> `ParsedSignal`  |

Errors always use `{"error": {"code", "message", "request_id", "details"?}}`.
`/signals/parse` returns 200 even when the signal has problems; check `errors`,
`warnings`, `notes` and `complete` in the body. 422 only for empty/too-long text.

## Signal parser conventions (`apps/api/app/signals/`)

- Deterministic regex rules; no network calls, no LLM, no market data.
- Never guess silently: missing direction/instrument/entry/SL and conflicting values
  are errors; entry ranges, missing lot size and unlabelled numbers are warnings;
  plain BUY/SELL is reported as MARKET with a note.
- Money maths uses `Decimal`; values are serialised as JSON numbers.
- Instruments and contract sizes live in `apps/api/app/instruments.py`. Contract
  sizes are ASSUMED defaults (`contract_size_assumed: true`) until verified against
  the broker's contract specification.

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

### Web (`apps/web`)

```powershell
cd apps/web
npm install                                  # first time / after dependency changes
Copy-Item .env.example .env.local            # optional; default API URL is http://localhost:8000
npm run lint                                 # ESLint
npm test                                     # Vitest, single run
npm run test:watch                           # Vitest, watch mode
npm run build                                # production build (also type-checks)
npm run dev                                  # start on http://localhost:3000
```

`NEXT_PUBLIC_API_URL` is inlined at build time; restart `npm run dev` after changing it.

Next.js 16 with Cache Components; read `apps/web/AGENTS.md` and the bundled docs in
`apps/web/node_modules/next/dist/docs/` before using unfamiliar Next APIs.

Design tokens live in `apps/web/src/app/globals.css` (`--siq-*` variables mapped to
Tailwind colors such as `bg-panel`, `border-line`, `text-ink-muted`, `text-up`, `text-down`).
Use the `.num` class (JetBrains Mono, tabular figures) for prices and other numbers.

### Both apps

```powershell
.\scripts\dev.ps1                            # API on :8000 and web on :3000, each in its own window
```

The script stops with an error if port 8000 or 3000 is already in use. The API only
allows CORS from `http://localhost:3000` by default (`SIGNALIQ_CORS_ORIGINS`).

Use `curl.exe` (not `Invoke-WebRequest`, which hangs here) for HTTP checks, e.g.
`curl.exe http://localhost:8000/health`.
