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

## Product requirements for later steps

- Step 5, exit levels when no TP is given: do NOT force a single TP. The report shows a
  table of candidate exit levels, from:
  - ATR multiples,
  - support/resistance levels,
  - R multiples 1:1.5, 1:2 and 1:3,

  and for each level: the probability of reaching it before the SL (from historical
  replay, with sample size and validation shown), the profit in dollars at the signal's
  lot size, and the expected value. The user chooses where to exit.

## Current status

- Done: Step 1 (setup), Step 2 (signal parser + "What I understood" panel),
  Step 2.1 (MARKET orders without an entry), Step 3 (BTC/ETH market data from
  Binance, candle cache, Markets page).
- Next: Step 4 (core checks).
- Market data: BTCUSD and ETHUSD only. EURUSD, XAUUSD, XAGUSD are "not connected yet"
  and must never be given substitute data.
- Signals are never stored. Only closed candles are cached (`apps/api/.cache/`, git-ignored).

## API endpoints

| Method | Path                         | Purpose                                                      |
| ------ | ---------------------------- | ------------------------------------------------------------ |
| GET    | `/health`                    | `{"status":"ok"}`                                            |
| GET    | `/version`                   | App name and version                                         |
| POST   | `/signals/parse`             | `{"text": str}` (1-2000 chars, not blank) -> `ParsedSignal`  |
| GET    | `/markets`                   | Instruments with status (`connected`/`not_connected`) and provider health |
| GET    | `/markets/{symbol}/price`    | Latest price, `fetched_at` (UTC), source and caveat. Reused for 5 s |
| GET    | `/markets/{symbol}/candles`  | `?timeframe=M5\|M15\|H1\|H4\|D1&limit=1..10000` (default H1, 500). Closed candles only |
| GET    | `/markets/{symbol}/coverage` | Cached candles per timeframe (count, range, gaps). Never calls the provider |

Errors always use `{"error": {"code", "message", "request_id", "details"?}}`.
`/signals/parse` returns 200 even when the signal has problems; check `errors`,
`warnings`, `notes` and `complete` in the body. 422 only for empty/too-long text.

Market error codes: `unknown_symbol` 404, `market_not_connected` 501,
`provider_rate_limited` 503 (+ `Retry-After`), `provider_geo_blocked` 502,
`provider_timeout` 504, `provider_unavailable` / `provider_error` / `provider_bad_data` 502.

## Market data (`apps/api/app/market/`)

- Provider: Binance public API, no key (`providers/binance.py`). Base URL
  `SIGNALIQ_BINANCE_BASE_URL` (default `https://api.binance.com`; fallback
  `https://data-api.binance.vision`). BTCUSD -> BTCUSDT, ETHUSD -> ETHUSDT.
- CAVEAT (shown in every response and in the UI): Binance prices are USDT SPOT prices
  and can differ from the broker's BTC/USD CFD price.
- Never fabricate data. Provider failures return an error; there is no fallback.
- Closed candles only. "Closed" is decided by Binance server time (`/api/v3/time`),
  never the local clock. Timestamps are UTC epoch ms of the candle OPEN time.
- Cache: SQLite `apps/api/.cache/candles.db`, tables `candles` and `coverage`.
  `coverage` remembers fetched ranges, so real exchange gaps (e.g. 16 H4 slots since
  2017) are not refetched and cached requests make zero network calls.
- Internal format: pandas DataFrame `open_time` int64 + OHLCV float64, validated in
  `candles.py`. Floats are fine for analysis; convert via `Decimal(str(x))` for money.
- Binance history starts 2017-08-17 (~81k H1, ~20k H4 candles). About 1 s per
  1000-candle page from this PC; cached reads take ~10 ms.
- Test data: recorded responses in `apps/api/tests/fixtures/binance/` and the
  synthetic `tests/fake_binance.py`. Both are labelled TEST FIXTURE and used only in tests.

## Signal parser conventions (`apps/api/app/signals/`)

- Deterministic regex rules; no network calls, no LLM, no market data.
- Never guess silently: missing direction/instrument/SL and conflicting values are
  errors; entry ranges, missing lot size and unlabelled numbers are warnings.
- Entry: STOP and LIMIT orders require an entry (error if missing). A MARKET order
  (explicit "market"/"now", or plain BUY/SELL) without a price is valid:
  `entry_source = "market_pending"`, `entry = null`, risk/reward null, SL/TP side checks
  skipped, and it can still be `complete`. With a stated price, `entry_source = "stated"`.
- `resolve_market_entry(parsed, live_price)` (pure, no network) fills `entry` and
  `entry_resolved_price` from a live price supplied by the caller, recomputes risk, and
  runs the side checks. Not yet wired to `/markets/{symbol}/price`; do that in Step 4/5.
- Missing TP is normal: the user often chooses their own exit (see Step 5 requirement).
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
pytest                                       # tests (no network)
pytest --run-live tests/test_market_live.py  # optional live Binance sanity test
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
