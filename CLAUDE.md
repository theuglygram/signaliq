# SignalIQ

## Product

SignalIQ is a personal web tool. The user pastes a trading signal (e.g.
"Sell Stop, 0.5 lots, BTC/USD, entry 58000, SL 59400"), and it analyses market
data and trends and reports how likely the trade is to reach take-profit before
stop-loss and the expected profit/loss in dollars.

Instruments: BTCUSD (Binance), XAUUSD, GBPUSD, EURUSD (Twelve Data). ETHUSD stays
connected but is not a priority. XAGUSD (silver) is in the registry but has no data:
it is not on the Twelve Data free plan. US30 and US100 are dropped for now (the parser
recognises them and says "not supported yet"). MT5 is NOT used.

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
3. BTC market data (3b: Twelve Data for gold and FX)
4. Core checks
5. Probability by historical replay + TP suggestions
6. Other instruments
7. Polish

## Product requirements (Step 5, implemented)

- Exit levels when no TP is given: do NOT force a single TP. The report shows a table of
  candidate exits (R multiples 1/1.5/2/3, ATR multiples 1/2/3, nearest S/R levels in the
  profit direction, plus any given TPs) with, for each: historical hit rate before the
  SL (with n, n_eff and 95% range), profit in dollars at the signal's lot, EV in R and $,
  median bars to hit. The best-EV level is marked; the user chooses where to exit.
- Wording: every number is a "historical hit rate of similar setups", never a
  prediction. Never "will win" or "probability of winning". Never an estimate without
  its sample size and range. No single numeric score.

## Current status

- Done: Step 1 (setup), Step 2 (signal parser + "What I understood" panel),
  Step 2.1 (MARKET orders without an entry), Step 3 (BTC/ETH market data from
  Binance, candle cache, Markets page), Step 4 (core market checks, `/signals/analyze`),
  Step 3b (Twelve Data provider for XAUUSD/GBPUSD/EURUSD, rate limiter, session-aware
  cache, GBPUSD, contract-size overrides), Step 5 (odds engine by historical replay,
  exit-level table, verdict, walk-forward validation, suggestions engine, UI).
- Step 5 patch (EV breakdown, "No measurable edge either way", stop_fill_bar_policy) is not committed yet.
- Next: Step 6/7 (other instruments, polish).
- Market data: BTCUSD/ETHUSD (Binance), XAUUSD/GBPUSD/EURUSD (Twelve Data).
  `/signals/analyze` works for all five. XAGUSD is "not connected" (Twelve Data plan)
  and must never be given substitute data.
- Signals are never stored. Only closed candles are cached (`apps/api/.cache/`, git-ignored).

## API endpoints

| Method | Path                         | Purpose                                                      |
| ------ | ---------------------------- | ------------------------------------------------------------ |
| GET    | `/health`                    | `{"status":"ok"}`                                            |
| GET    | `/version`                   | App name and version                                         |
| POST   | `/signals/parse`             | `{"text": str}` (1-2000 chars, not blank) -> `ParsedSignal`  |
| POST   | `/signals/analyze`           | `{"text": str, "timeframe"?: "M15"\|"H1"\|"H4" (default H1), "horizon_bars"?: 1..500}` -> `AnalysisReport`: resolved signal, live price, trends, levels, checks, `odds`, `suggestions`, reproducibility. `analyzed:false` + `reason` if the parse has errors/no entry; 501 `market_not_connected` (with `details.parsed`) for instruments without data. Provider failures while loading the replay history (e.g. Twelve Data budget used up) give `odds.available:false` + `reason` + `error_code`; the checks are still returned |
| GET    | `/odds/validation/{symbol}`  | `?timeframe=M15\|H1\|H4&horizon_bars=` Walk-forward validation summary (reliability table, Brier/log-loss per estimator, whether trend context helps). Memoised; also saved to `.cache/odds_validation/` |
| GET    | `/markets`                   | `providers` (configured, health, Twelve Data `usage` today/800) and `instruments` (status `connected`/`not_configured`/`not_connected`, `market` session, last H1 candle, price decimals, contract size + source) |
| GET    | `/markets/{symbol}/price`    | Latest price, `fetched_at` (UTC), source, caveat, `market` (open/closed). Reused 5 s (Binance) / 60 s (Twelve Data), and while closed |
| GET    | `/markets/{symbol}/candles`  | `?timeframe=M5\|M15\|H1\|H4\|D1&limit=1..10000` (default H1, 500). Closed candles only; `volume` null when not provided; `market` |
| GET    | `/markets/{symbol}/coverage` | Cached candles per timeframe (count, range, gaps excluding market closures). Never calls the provider |

Errors always use `{"error": {"code", "message", "request_id", "details"?}}`.
`/signals/parse` returns 200 even when the signal has problems; check `errors`,
`warnings`, `notes` and `complete` in the body. 422 only for empty/too-long text.

Market error codes: `unknown_symbol` 404, `market_not_connected` 501,
`provider_rate_limited` 503 (+ `Retry-After`), `provider_daily_limit` 503 (+ `Retry-After`
to 00:00 UTC), `provider_not_configured` 503 (missing key), `provider_auth_failed` 502,
`provider_geo_blocked` 502, `provider_timeout` 504,
`provider_unavailable` / `provider_error` / `provider_bad_data` 502.

## Market data (`apps/api/app/market/`)

- Routing: `MarketDataService` takes several providers; each symbol goes to the provider
  whose `supported_symbols()` include it (`instruments.py` also names each instrument's
  provider and session calendar).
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
- Test data: recorded responses in `apps/api/tests/fixtures/binance/` and
  `tests/fixtures/twelvedata/` (key removed), and the synthetic `tests/fake_binance.py`,
  `tests/fake_twelvedata.py`. All labelled TEST FIXTURE and used only in tests.

### Twelve Data (`providers/twelvedata.py`, `ratelimit.py`, `sessions.py`)

- Free plan, key in `SIGNALIQ_TWELVEDATA_API_KEY` (only in `apps/api/.env`). The key is a
  `SecretStr`, sent only in the `Authorization: apikey` header (never in URLs), never
  logged, and scrubbed from any provider message. Missing key -> `provider_not_configured`
  and `/markets` status `not_configured`; nothing is sent.
- Symbols: XAUUSD -> XAU/USD, GBPUSD -> GBP/USD, EURUSD -> EUR/USD. XAG/USD answers 404
  "available starting with the Grow plan" (checked 2026-12-01): not connected.
- Limits: 8 requests/min, 800/UTC day. `RequestBudget` records every request in SQLite
  (`.cache/provider_usage.db`) BEFORE sending (failed requests also cost a credit), waits
  for a slot in a rolling 61 s window (max 75 s, then `provider_rate_limited`), and
  refuses at the daily cap (`provider_daily_limit`). Provider-reported 429s block the
  minute or the day. Usage counts only SignalIQ's own requests.
- Price TTL 60 s (`SIGNALIQ_TWELVEDATA_PRICE_TTL_S`); while the market is closed, a price
  fetched after the close is reused. The Markets page polls no faster than the TTL and
  not at all while closed.
- Raw feed quirks (observed live): candles exist 24/7 including closed weekends (gold flat,
  FX drifting); the in-progress candle is included; no volume for FX/metals; its 4h and
  daily bars shift with daylight saving. So: weekend candles are dropped by the session
  calendar; "closed" uses Twelve Data's clock (HTTP `Date` header); volume is NaN/null;
  only 5min/15min/1h are requested, and H4/D1 are BUILT FROM CLOSED H1:
  H4 = fixed UTC 4-hour buckets (00..20 UTC, same grid as Binance),
  D1 = New York trading day 17:00 -> 17:00, labelled 00:00 UTC of the trading date
  (Mon-Fri; Monday includes the Sunday-evening open).
- Pagination: `start_date`/`end_date` are inclusive; a capped page (5000) holds the
  LATEST rows, so pages walk backwards via `end_date`. "Data not found" = no data
  (before history), recorded as covered.
- Sessions (`sessions.py`): forex closed Fri 17:00 -> Sun 17:00 New York, metals
  Fri 17:00 -> Sun 18:00 (follows US DST). Holidays and early closes are NOT modelled
  (Christmas/New Year show as gaps; Twelve Data's 2025 feed also lacks the first 1-2 hours
  after the Sunday open). `market` in API responses comes from this calendar.
- Cache: `coverage` (fetched ranges, including empty ones) is separate from `candles`, so
  weekends are never refetched; ranges entirely inside a closure are marked covered
  without any request. `volume` is nullable (old caches are migrated once).
- Measured 2026-12-01 (10,000 candles each): H1 back to Apr 2025 for 3-4 requests per
  symbol; H4 back to Aug 2020 for 9-10 requests; 1000 D1 back to Oct 2022 for ~7.
  Cold fetches take 4-64 s (mostly rate-limit spacing); cached reads 0.07-0.17 s.
  A cold gold analysis costs ~8-9 requests; later ones ~1-4 (new candles + price).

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
  sizes are ASSUMED defaults (`contract_size_source: "default"`,
  `contract_size_assumed: true`) until set in `apps/api/instruments.override.json`
  (git-ignored; copy `instruments.override.example.json`, restart the API). Overrides are
  reported as `contract_size_source: "override"`. An invalid file stops the API at start.
- GBPUSD aliases: GBP/USD, GBP, POUND, CABLE (contract size 100000).
- US30 (US30, DJ30, DOW, DOW JONES) and US100 (US100, NAS100, NASDAQ, USTEC) give the
  error `instrument_not_supported_yet`, not "unknown instrument".

## Setup analysis (`apps/api/app/analysis/`, Step 4)

- NO probability and NO combined score. Checks are factual: status good / caution /
  bad / info, a plain message and the numbers behind it. Every report carries the
  disclaimer "These are facts about the setup, not a probability...".
- `indicators.py`: in-house EMA 20/50/200, RSI 14 (Wilder), MACD 12/26/9, ATR 14
  (Wilder), Bollinger 20/2 (population std), volume vs previous-20 average. NaN when
  data is short, never a partial value. Conventions are documented in the module and
  tested against hand-computed references (`tests/test_indicators.py`).
- `structure.py`: fractal pivots (window 3), confirmed only after `window` later
  closed candles (no look-ahead, tested); HH/HL vs LH/LL vs range; S/R by clustering
  H1+H4 pivots within 0.5 H1 ATR; trend per M15/H1/H4/D1 = up/down needs >= 3 of 4
  signals (close vs EMA50, EMA order, EMA50 slope, swings) and none opposite.
- The Step 4 checks stay factual (no rates in them). The report disclaimer is now "The
  checks are facts about the setup. The odds are historical hit rates of similar setups,
  not a prediction."
- `setup.py`: checks are order validity vs live price, entry distance, trend
  alignment, SL distance (1-4 H1 ATR), SL vs structure, S/R obstacles, momentum,
  volatility/volume and risk in dollars. Market orders use `resolve_market_entry`.
- `config.py`: ALL thresholds in `AnalysisConfig` (commented). The report includes
  the config, analysis time and candle ranges per timeframe (reproducibility).
- Data: 1000 closed candles per timeframe (5x EMA200). Uses the Step 3 cache: about
  2 s on a cold cache, about 0.3 s warm.
- Live price and candles are Binance USDT spot (see the caveat above), so order validity
  vs "the live price" is vs Binance, not the broker's quote.
- Tests use `tests/synthetic_market.py` (SYNTHETIC TEST FIXTURE, never real data).

## Odds engine (`apps/api/app/odds/`, Step 5)

- `config.py`: ALL defaults in `OddsConfig` (commented): timeframes M15/H1/H4 (default H1),
  10,000 candles, horizon M15 96 / H1 48 / H4 30 bars, pending trigger window 96/24/6,
  min 100 trend-matched trials, min 30 trials, exit multiples, SL alternatives, 70% hold-out
  split, validation grid. Every report includes the config.
- `replay.py` (pure numpy, vectorised): one trial per historical bar with a valid ATR14 and
  enough future bars. Distances are ATR multiples (signal's distance / ATR now), applied
  with each trial's OWN ATR. Market: enter at close[i], walk i+1..i+horizon. Same bar
  reaches SL and target -> SL first, flagged ambiguous. Neither -> TIMEOUT at the close of
  bar i+horizon with its realised R. Pending: virtual order at the same ATR distance on the
  correct side, may trigger within the window, fills at the level or at the open on a gap;
  on the fill bar the target never counts; the SL counts for LIMIT orders if the range
  reaches it. For STOP orders it depends on `OddsConfig.stop_fill_bar_policy`:
  `"close_beyond_sl"` (default) = only if the fill bar CLOSES beyond the SL (the bar's far
  extreme normally came before the fill); `"conservative"` = if the bar's range reaches
  it (the earlier rule). The active policy is in `odds.params.stop_fill_bar_policy` and
  in `odds.policy_note` (shown under the odds in the UI). Spread (override file `spread_points`, price units) is converted to
  ATRs and applied as bid/ask on entry and exit; 0 = "spread not included".
  `trend_states()` = Step 4's trend rule at every bar using only bars <= i (tested
  against `classify_trend` on truncated history).
- `stats.py` / `summary.py`: Wilson 95% interval on n_eff = n / mean bars to resolution
  (overlapping trials are correlated); EV in R with a normal interval on n_eff;
  break-even = 1/(1+RR); pending: P(triggered), stats given triggered, and per-signal
  figures where an unfilled order is 0R.
- EV breakdown (exact, tested): EV = TP% x RR - SL% x 1R + timeout% x mean timeout R
  (`ev_from_tp`, `ev_from_sl`, `ev_from_timeout`, `timeout_mean_r` on every estimate,
  shown in the UI). Break-even ignores timeouts, so a hit rate below break-even can have
  a positive EV when trades still open at the horizon are on average in profit (e.g. the
  BTC sell stop on 2026-12-02: 25% x 2R - 49% x 1R + 26% x +0.24R = +0.08R).
- `engine.py`: reference target = TP1, else 2R (a neutral reference, not the best row).
  Conditional = trials with the same trend state as now (relative to direction); fewer
  than 100 -> "too few similar cases", baseline only. The verdict (above / not
  distinguishable from / below break-even, from the 95% range vs break-even) uses the
  conditional subset ONLY if walk-forward validation says it beats the baseline; reasons
  also quote the Step 4 trend/SL/obstacle/order checks.
- `validation.py` + `scripts/validate_odds.py`: test setups (both directions, SL 0.75-3 ATR,
  RR 1-3) sampled from the last 30%; each estimate uses only trials whose data ended at
  or before the setup bar (prefix sums; tested by rewriting the future). Estimators:
  train (first 70%), expanding (what the app uses), rolling, conditional, naive
  sl/(sl+tp). Reports reliability table, Brier, log-loss, calibration error, and whether
  conditional beats expanding by > 2 SE (SE on test bars / mean bars). Needs >= 2,000
  candles. Memoised per (symbol, tf, horizon, last candle).
- `suggestions.py`: same replay for SL alternatives (beyond the nearest confirmed swing +
  0.25 ATR; fixed 1/1.5/2 ATR; target PRICE kept) and pullback entries (limit at nearest
  S/R level, EMA20, EMA50 within 3 ATR; same SL distance and target). Compared by EV per
  signal opportunity (payoffs differ, so hit rates alone are not comparable).
  "Meaningful improvement" = EV ranges do not overlap AND better on both the earlier part
  (trials ending before the 70% split) and the later part (starting after it). Equal-risk
  lot = original $ risk / (new SL distance x contract size), rounded DOWN to 0.01.
  Action, in order: Wait for a better entry / Take with changes (best meaningful
  alternative) > Take as given (ONLY when the original's verdict is above break-even) >
  Skip (every candidate below break-even, or not distinguishable with EV <= 0; a
  candidate whose EV range is entirely above zero never counts against it) > "No
  measurable edge either way" (otherwise, e.g. near break-even; the reasons say whether
  the hit-rate range includes break-even and the EV range includes zero).
- `signal.py`: glue from the resolved signal; never raises for data problems.
- Validation on H1, 2026-12-02 (10,000 candles each, 4,000 test setups): calibration error
  BTC 1.2, XAU 2.1, EUR 2.0 points; replay Brier slightly below the naive formula but NOT
  significantly; trend context does NOT help out of sample on any of the three.
- Timings (this PC): warm analysis ~0.5 s; first call in a process ~2-4 s (validation
  once); cold M15 gold (10,000 candles from Twelve Data) 6.9 s and 5 credits.
- Tests: `tests/test_odds_replay.py`, `test_odds_engine.py`, `test_odds_suggestions.py`
  (synthetic series only: deterministic trends, seeded random walks, crafted bars).

## Commands (PowerShell)

### API (`apps/api`)

```powershell
cd apps/api
py -3.12 -m venv .venv                       # first time only
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest                                       # tests (no network)
pytest --run-live tests/test_market_live.py  # optional live Binance sanity test
pytest --run-live tests/test_twelvedata_live.py  # optional live Twelve Data test (3 credits)
ruff check .                                 # lint
uvicorn app.main:app --reload --port 8000    # start on http://localhost:8000
```

Odds validation (from the repo root):
`apps\api\.venv\Scripts\python.exe scripts\validate_odds.py BTCUSD XAUUSD EURUSD --timeframe H1`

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
