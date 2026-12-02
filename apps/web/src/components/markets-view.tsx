"use client";

import { useCallback, useEffect, useState } from "react";

import {
  ApiFailure,
  type CoverageResponse,
  formatUtc,
  getCoverage,
  getMarkets,
  getPrice,
  type MarketInfo,
  type MarketsResponse,
  type MarketSession,
  type PriceResponse,
  type ProviderStatus,
  syncCandles,
  TIMEFRAMES,
} from "@/lib/markets";

// Never poll faster than the API reuses a price; each Twelve Data fetch costs a credit.
const MIN_PRICE_REFRESH_MS = 15_000;
const SYNC_LIMIT = 1000;

const PROVIDER_LABELS: Record<string, string> = {
  binance: "Binance",
  twelvedata: "Twelve Data",
};

type Load<T> =
  | { state: "loading" }
  | { state: "ok"; data: T }
  | { state: "error"; failure: ApiFailure };

function toFailure(err: unknown): ApiFailure {
  return err instanceof ApiFailure ? err : new ApiFailure("server", "Unexpected error.");
}

function providerLabel(name: string | null): string {
  return name ? (PROVIDER_LABELS[name] ?? name) : "—";
}

function FailureBox({ failure, title }: { failure: ApiFailure; title?: string }) {
  const heading =
    title ??
    (failure.kind === "offline"
      ? "API offline"
      : failure.code === "provider_not_configured"
        ? "API key missing"
        : failure.code === "provider_daily_limit"
          ? "Daily request budget used up"
          : failure.kind === "provider"
            ? "Market data provider error"
            : "Request failed");
  return (
    <div role="alert" className="rounded-md border border-down/40 bg-down-soft px-3 py-2.5">
      <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-down">{heading}</p>
      <p className="mt-1 text-[13px] text-ink">{failure.message}</p>
    </div>
  );
}

function MarketBadge({ market }: { market: MarketSession | null }) {
  if (!market) return null;
  return market.open ? (
    <span className="rounded border border-up/40 bg-up-soft px-2 py-0.5 text-[11px] text-up">
      Market open
    </span>
  ) : (
    <span className="rounded border border-warn/40 bg-warn/10 px-2 py-0.5 text-[11px] text-warn">
      Market closed
    </span>
  );
}

function PricePanel({ market }: { market: MarketInfo }) {
  const { symbol } = market;
  const [price, setPrice] = useState<Load<PriceResponse>>({ state: "loading" });
  const isOpen = market.market?.open ?? true;
  const refreshMs = Math.max(MIN_PRICE_REFRESH_MS, (market.price_ttl_seconds ?? 0) * 1000);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    const run = async () => {
      if (typeof document !== "undefined" && document.hidden) return;
      try {
        const data = await getPrice(symbol, controller.signal);
        if (active) setPrice({ state: "ok", data });
      } catch (err) {
        if (active && !controller.signal.aborted) setPrice({ state: "error", failure: toFailure(err) });
      }
    };
    run();
    // A closed market's price cannot change: fetch once, don't spend credits polling.
    const id = isOpen ? setInterval(run, refreshMs) : undefined;
    return () => {
      active = false;
      controller.abort();
      if (id) clearInterval(id);
    };
  }, [symbol, isOpen, refreshMs]);

  if (price.state === "loading") {
    return <p className="text-sm text-ink-muted">Loading price…</p>;
  }
  if (price.state === "error") {
    return (
      <div className="space-y-2">
        <p className="text-sm text-ink-faint">Price unavailable</p>
        <FailureBox failure={price.failure} />
      </div>
    );
  }
  const p = price.data;
  const closed = !p.market.open;
  return (
    <div>
      <p className="num text-2xl font-medium tracking-tight text-ink">
        {p.price.toLocaleString("en-US", {
          minimumFractionDigits: market.price_decimals,
          maximumFractionDigits: market.price_decimals,
        })}
        <span className="ml-2 font-sans text-xs font-normal text-ink-faint">
          {p.source.quote_currency}
        </span>
      </p>
      <p className="mt-1 text-xs text-ink-muted">
        {p.source.label} · {p.provider_symbol} · fetched{" "}
        <span className="num">{formatUtc(p.fetched_at, true)}</span>
        {p.cached && <span className="text-ink-faint"> (reused)</span>}
      </p>
      {closed && p.market.note && (
        <p className="mt-1.5 text-xs text-warn">{p.market.note}</p>
      )}
    </div>
  );
}

function CoverageTable({ market }: { market: MarketInfo }) {
  const { symbol } = market;
  const [coverage, setCoverage] = useState<Load<CoverageResponse>>({ state: "loading" });
  const [syncing, setSyncing] = useState<string | null>(null);
  const [syncError, setSyncError] = useState<ApiFailure | null>(null);

  const refresh = useCallback(async () => {
    try {
      setCoverage({ state: "ok", data: await getCoverage(symbol) });
    } catch (err) {
      setCoverage({ state: "error", failure: toFailure(err) });
    }
  }, [symbol]);

  useEffect(() => {
    let active = true;
    getCoverage(symbol)
      .then((data) => active && setCoverage({ state: "ok", data }))
      .catch((err) => active && setCoverage({ state: "error", failure: toFailure(err) }));
    return () => {
      active = false;
    };
  }, [symbol]);

  async function sync() {
    setSyncError(null);
    try {
      for (const tf of TIMEFRAMES) {
        setSyncing(tf);
        await syncCandles(symbol, tf, SYNC_LIMIT);
      }
    } catch (err) {
      setSyncError(toFailure(err));
    } finally {
      setSyncing(null);
      await refresh();
    }
  }

  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-ink-faint">
          Closed candles cached locally (UTC). In-progress candles are never stored.
          {market.market && " Weekend closures are not counted as gaps."}
        </p>
        <button
          type="button"
          onClick={sync}
          disabled={syncing !== null}
          className="h-7 rounded-md border border-line-strong bg-panel-raised px-3 text-xs text-ink transition-colors hover:border-ink-faint disabled:cursor-not-allowed disabled:opacity-50"
        >
          {syncing ? `Syncing ${syncing}…` : `Sync latest ${SYNC_LIMIT.toLocaleString("en-US")}`}
        </button>
      </div>
      {market.provider === "twelvedata" && (
        <p className="mb-2 text-xs text-ink-faint">
          A first sync uses about 12 Twelve Data requests and can take a minute or two (8 per
          minute). Cached candles cost nothing.
        </p>
      )}

      {syncError && (
        <div className="mb-2">
          <FailureBox failure={syncError} title="Sync failed" />
        </div>
      )}

      {coverage.state === "loading" && <p className="text-sm text-ink-muted">Loading…</p>}
      {coverage.state === "error" && <FailureBox failure={coverage.failure} />}
      {coverage.state === "ok" && (
        <div className="overflow-x-auto">
          <table className="num w-full min-w-[34rem] text-[13px]">
            <thead>
              <tr className="text-left text-[11px] text-ink-faint">
                <th scope="col" className="pb-1.5 font-normal">Timeframe</th>
                <th scope="col" className="pb-1.5 text-right font-normal">Candles</th>
                <th scope="col" className="pb-1.5 pl-4 font-normal">From</th>
                <th scope="col" className="pb-1.5 font-normal">To (last closed)</th>
                <th scope="col" className="pb-1.5 text-right font-normal">Gaps</th>
              </tr>
            </thead>
            <tbody>
              {coverage.data.timeframes.map((row) => (
                <tr key={row.timeframe} className="border-t border-line/70">
                  <td className="py-1.5 text-ink-muted">{row.timeframe}</td>
                  <td className="py-1.5 text-right">
                    {row.count ? row.count.toLocaleString("en-US") : <span className="text-ink-faint">0</span>}
                  </td>
                  {row.count ? (
                    <>
                      <td className="py-1.5 pl-4">{formatUtc(row.first_open_at)}</td>
                      <td className="py-1.5">{formatUtc(row.last_open_at)}</td>
                      <td className="py-1.5 text-right">
                        {row.missing_candles ? (
                          <span className="text-warn">{row.missing_candles}</span>
                        ) : (
                          "0"
                        )}
                      </td>
                    </>
                  ) : (
                    <td colSpan={3} className="py-1.5 pl-4 font-sans text-xs text-ink-faint">
                      Not cached yet
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function MarketHeader({ market }: { market: MarketInfo }) {
  return (
    <div className="flex min-h-10 flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2">
      <h2 id={`market-${market.symbol}`} className="num text-[13px] font-medium text-ink">
        {market.symbol}
        <span className="ml-2 font-sans text-xs font-normal text-ink-faint">
          {market.display_name}
        </span>
      </h2>
      <div className="flex flex-wrap items-center gap-2">
        <MarketBadge market={market.market} />
        <span className="rounded border border-line-strong px-2 py-0.5 text-[11px] text-ink-muted">
          {market.source?.label ?? providerLabel(market.provider)}
        </span>
      </div>
    </div>
  );
}

function ContractSize({ market }: { market: MarketInfo }) {
  const override = market.contract_size_source === "override";
  return (
    <p className="text-xs text-ink-muted">
      1 lot = <span className="num">{market.contract_size.toLocaleString("en-US")}</span> units{" "}
      <span className={override ? "text-ink" : "text-warn"}>
        ({override ? "your override" : "assumed default"})
      </span>
    </p>
  );
}

function ConnectedMarket({ market }: { market: MarketInfo }) {
  const closed = market.market && !market.market.open;
  return (
    <section aria-labelledby={`market-${market.symbol}`} className="rounded-lg border border-line bg-panel">
      <MarketHeader market={market} />
      <div className="grid gap-5 p-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="space-y-3">
          <PricePanel market={market} />
          {closed && market.market?.note && (
            <p role="status" className="rounded-md border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn">
              {market.market.note}
            </p>
          )}
          <p className="text-xs text-ink-muted">
            Last {market.last_candle_timeframe} candle:{" "}
            <span className="num">{formatUtc(market.last_candle_at)}</span>
          </p>
          <ContractSize market={market} />
          {market.source && <p className="text-xs leading-relaxed text-warn">{market.source.caveat}</p>}
        </div>
        <CoverageTable market={market} />
      </div>
    </section>
  );
}

function NotConfiguredMarket({ market }: { market: MarketInfo }) {
  return (
    <section aria-labelledby={`market-${market.symbol}`} className="rounded-lg border border-line bg-panel">
      <MarketHeader market={market} />
      <div className="p-4">
        <div role="alert" className="rounded-md border border-warn/40 bg-warn/10 px-3 py-2.5">
          <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-warn">
            {providerLabel(market.provider)} API key missing
          </p>
          <p className="mt-1 text-[13px] text-ink">{market.message}</p>
          <p className="mt-1 text-xs text-ink-muted">No prices or candles are shown until the key is set.</p>
        </div>
      </div>
    </section>
  );
}

function ProvidersPanel({ providers }: { providers: ProviderStatus[] }) {
  return (
    <section aria-labelledby="providers" className="rounded-lg border border-line bg-panel">
      <div className="flex h-10 items-center border-b border-line px-4">
        <h2 id="providers" className="text-[11px] font-medium uppercase tracking-[0.14em] text-ink-muted">
          Data providers
        </h2>
      </div>
      <ul>
        {providers.map((p) => {
          const u = p.usage;
          const pct = u ? Math.min(100, (u.used_today / u.daily_limit) * 100) : 0;
          return (
            <li key={p.name} className="border-b border-line/70 px-4 py-2.5 last:border-b-0">
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="text-[13px] text-ink">{providerLabel(p.name)}</span>
                <span className={`text-xs ${p.configured ? "text-ink-faint" : "text-warn"}`}>
                  {p.configured ? (u ? "API key set" : "no key needed") : "API key missing"}
                </span>
                {u && (
                  <span className="num ml-auto text-xs text-ink-muted" aria-label={`${providerLabel(p.name)} usage today`}>
                    {u.used_today.toLocaleString("en-US")} / {u.daily_limit.toLocaleString("en-US")} requests today ·{" "}
                    {u.per_minute_limit}/min
                  </span>
                )}
              </div>
              {u && (
                <>
                  <div className="mt-1.5 h-1 overflow-hidden rounded bg-inset">
                    <div
                      className={`h-full ${u.exhausted ? "bg-down" : pct > 80 ? "bg-warn" : "bg-up"}`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  <p className="mt-1 text-[11px] text-ink-faint">
                    {u.exhausted ? "Daily budget used up. " : ""}Resets {formatUtc(u.resets_at)}. {u.note}
                  </p>
                </>
              )}
              {p.last_error_code && (
                <p className="mt-1 text-[11px] text-down">
                  Last error {formatUtc(p.last_error_at)}: {p.last_error_message}
                </p>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

export function MarketsView() {
  const [markets, setMarkets] = useState<Load<MarketsResponse>>({ state: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    getMarkets(controller.signal)
      .then((data) => setMarkets({ state: "ok", data }))
      .catch((err) => {
        if (!controller.signal.aborted) setMarkets({ state: "error", failure: toFailure(err) });
      });
    return () => controller.abort();
  }, []);

  if (markets.state === "loading") return <p className="text-sm text-ink-muted">Loading markets…</p>;
  if (markets.state === "error") return <FailureBox failure={markets.failure} />;

  const shown = markets.data.instruments.filter((m) => m.status !== "not_connected");
  const notConnected = markets.data.instruments.filter((m) => m.status === "not_connected");

  return (
    <div className="flex flex-col gap-4">
      <ProvidersPanel providers={markets.data.providers} />

      {shown.map((m) =>
        m.status === "connected" ? (
          <ConnectedMarket key={m.symbol} market={m} />
        ) : (
          <NotConfiguredMarket key={m.symbol} market={m} />
        ),
      )}

      {notConnected.length > 0 && (
        <section aria-labelledby="not-connected" className="rounded-lg border border-line bg-panel">
          <div className="flex h-10 items-center border-b border-line px-4">
            <h2 id="not-connected" className="text-[11px] font-medium uppercase tracking-[0.14em] text-ink-muted">
              Not connected
            </h2>
          </div>
          <ul>
            {notConnected.map((m) => (
              <li key={m.symbol} className="border-b border-line/70 px-4 py-2 last:border-b-0">
                <div className="flex flex-wrap items-baseline gap-x-3">
                  <span className="num text-[13px] text-ink">{m.symbol}</span>
                  <span className="text-xs text-ink-faint">{m.display_name}</span>
                  <span className="ml-auto text-xs text-ink-faint">No data</span>
                </div>
                {m.message && <p className="mt-1 text-xs text-ink-muted">{m.message}</p>}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
