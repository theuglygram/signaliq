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
  type PriceResponse,
  syncCandles,
  TIMEFRAMES,
} from "@/lib/markets";

const PRICE_REFRESH_MS = 15_000;
const SYNC_LIMIT = 1000;

type Load<T> =
  | { state: "loading" }
  | { state: "ok"; data: T }
  | { state: "error"; failure: ApiFailure };

function toFailure(err: unknown): ApiFailure {
  return err instanceof ApiFailure ? err : new ApiFailure("server", "Unexpected error.");
}

function FailureBox({ failure, title }: { failure: ApiFailure; title?: string }) {
  const heading =
    title ??
    (failure.kind === "offline"
      ? "API offline"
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

function PricePanel({ symbol }: { symbol: string }) {
  const [price, setPrice] = useState<Load<PriceResponse>>({ state: "loading" });

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    const run = async () => {
      try {
        const data = await getPrice(symbol, controller.signal);
        if (active) setPrice({ state: "ok", data });
      } catch (err) {
        if (active && !controller.signal.aborted) setPrice({ state: "error", failure: toFailure(err) });
      }
    };
    run();
    const id = setInterval(run, PRICE_REFRESH_MS);
    return () => {
      active = false;
      controller.abort();
      clearInterval(id);
    };
  }, [symbol]);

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
  return (
    <div>
      <p className="num text-2xl font-medium tracking-tight text-ink">
        {p.price.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
        <span className="ml-2 font-sans text-xs font-normal text-ink-faint">
          {p.source.quote_currency}
        </span>
      </p>
      <p className="mt-1 text-xs text-ink-muted">
        {p.source.label} · {p.provider_symbol} · fetched{" "}
        <span className="num">{formatUtc(p.fetched_at, true)}</span>
      </p>
    </div>
  );
}

function CoverageTable({ symbol }: { symbol: string }) {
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

function ConnectedMarket({ market }: { market: MarketInfo }) {
  return (
    <section
      aria-labelledby={`market-${market.symbol}`}
      className="rounded-lg border border-line bg-panel"
    >
      <div className="flex h-10 items-center justify-between border-b border-line px-4">
        <h2 id={`market-${market.symbol}`} className="num text-[13px] font-medium text-ink">
          {market.symbol}
          <span className="ml-2 font-sans text-xs font-normal text-ink-faint">
            {market.display_name}
          </span>
        </h2>
        <span className="rounded border border-line-strong px-2 py-0.5 text-[11px] text-ink-muted">
          {market.source?.label}
        </span>
      </div>
      <div className="grid gap-5 p-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="space-y-3">
          <PricePanel symbol={market.symbol} />
          {market.source && (
            <p className="text-xs leading-relaxed text-warn">{market.source.caveat}</p>
          )}
        </div>
        <CoverageTable symbol={market.symbol} />
      </div>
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

  const connected = markets.data.instruments.filter((m) => m.status === "connected");
  const notConnected = markets.data.instruments.filter((m) => m.status !== "connected");

  return (
    <div className="flex flex-col gap-4">
      {connected.map((m) => (
        <ConnectedMarket key={m.symbol} market={m} />
      ))}

      <section aria-labelledby="not-connected" className="rounded-lg border border-line bg-panel">
        <div className="flex h-10 items-center border-b border-line px-4">
          <h2
            id="not-connected"
            className="text-[11px] font-medium uppercase tracking-[0.14em] text-ink-muted"
          >
            Not connected yet
          </h2>
        </div>
        <ul>
          {notConnected.map((m) => (
            <li
              key={m.symbol}
              className="flex flex-wrap items-baseline gap-x-3 border-b border-line/70 px-4 py-2 last:border-b-0"
            >
              <span className="num text-[13px] text-ink">{m.symbol}</span>
              <span className="text-xs text-ink-faint">{m.display_name}</span>
              <span className="ml-auto text-xs text-ink-faint">No data yet</span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
