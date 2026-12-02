import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { MarketInfo, MarketsResponse } from "@/lib/markets";

import { MarketsView } from "./markets-view";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// TEST FIXTURES: API response shapes only. Not market data.
const binanceSource = {
  provider: "binance",
  market: "spot",
  quote_currency: "USDT",
  label: "Binance spot, USDT",
  caveat: "Binance spot price in USDT. It can differ from your broker's CFD price.",
};
const tdSource = {
  provider: "twelvedata",
  market: "spot",
  quote_currency: "USD",
  label: "Twelve Data (spot)",
  caveat: "Twelve Data (spot), may differ from the broker's price.",
};
const OPEN = { open: true, calendar: "24x7", closed_since: null, reopens_at: null, next_close: null, note: null };
const WEEKEND_NOTE =
  "Market closed for the weekend since Fri 27 Nov 22:00 UTC; reopens Sun 29 Nov 22:00 UTC. Prices and candles are from before the close.";
const CLOSED = {
  open: false,
  calendar: "forex",
  closed_since: "2026-11-27T22:00:00.000Z",
  reopens_at: "2026-11-29T22:00:00.000Z",
  next_close: null,
  note: WEEKEND_NOTE,
};

function instrument(overrides: Partial<MarketInfo>): MarketInfo {
  return {
    symbol: "BTCUSD",
    display_name: "Bitcoin / US Dollar",
    status: "connected",
    message: null,
    provider: "binance",
    provider_symbol: "BTCUSDT",
    source: binanceSource,
    timeframes: ["M5", "M15", "H1", "H4", "D1"],
    market: OPEN,
    last_candle_timeframe: "H1",
    last_candle_at: null,
    price_ttl_seconds: 5,
    price_decimals: 2,
    contract_size: 1,
    contract_size_source: "default",
    ...overrides,
  } as MarketInfo;
}

const silver = instrument({
  symbol: "XAGUSD",
  display_name: "Silver / US Dollar",
  status: "not_connected",
  message: "Silver (XAG/USD) is not included in the Twelve Data free plan.",
  provider: "twelvedata",
  provider_symbol: null,
  source: null,
  timeframes: [],
  market: null,
});

function marketsBody(instruments: MarketInfo[], tdConfigured = true): MarketsResponse {
  return {
    providers: [
      {
        name: "binance", configured: true, message: null, base_url: null, last_success_at: null,
        last_error_code: null, last_error_message: null, last_error_at: null, usage: null,
      },
      {
        name: "twelvedata",
        configured: tdConfigured,
        message: tdConfigured ? null : "Twelve Data API key is missing. Add SIGNALIQ_TWELVEDATA_API_KEY=<your key> to apps/api/.env and restart the API.",
        base_url: null, last_success_at: null, last_error_code: null, last_error_message: null, last_error_at: null,
        usage: {
          day: "2026-11-28", used_today: 61, daily_limit: 800, per_minute_limit: 8, used_last_minute: 0,
          exhausted: false, resets_at: "2026-11-29T00:00:00.000Z", note: "Counts only requests made by SignalIQ.",
        },
      },
    ],
    instruments,
  };
}

const coverage = (symbol: string) => ({
  symbol,
  provider_symbol: symbol,
  source: binanceSource,
  market: OPEN,
  timeframes: ["M5", "M15", "H1", "H4", "D1"].map((timeframe) => ({
    timeframe, count: 0, first_open_time: null, last_open_time: null,
    first_open_at: null, last_open_at: null, missing_candles: 0, ranges: 0,
  })),
});

const json = (status: number, body: unknown) =>
  Promise.resolve(
    new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }),
  );

describe("MarketsView", () => {
  it("shows a provider error instead of a price, never a placeholder value", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/markets")) return json(200, marketsBody([instrument({}), silver]));
        if (url.endsWith("/price"))
          return json(503, {
            error: {
              code: "provider_rate_limited",
              message: "Binance rate-limited this IP (HTTP 429). Try again in 45s.",
              request_id: "test",
            },
          });
        if (url.endsWith("/coverage")) return json(200, coverage("BTCUSD"));
        return json(404, {});
      }),
    );

    render(<MarketsView />);

    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Market data provider error")).toBeTruthy();
    expect(within(alert).getByText(/rate-limited this IP/)).toBeTruthy();
    expect(screen.getByText("Price unavailable")).toBeTruthy();
    const section = screen.getByRole("region", { name: /BTCUSD/ });
    expect(section.textContent).not.toMatch(/\d{1,3}(,\d{3})+\.\d{2}/);
    // Unavailable instruments are listed honestly, with the reason.
    const notConnected = screen.getByRole("region", { name: "Not connected" });
    expect(within(notConnected).getByText("XAGUSD")).toBeTruthy();
    expect(within(notConnected).getByText(/not included in the Twelve Data free plan/)).toBeTruthy();
  });

  it("shows API offline when the API cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    render(<MarketsView />);
    expect(await screen.findByText("API offline")).toBeTruthy();
  });

  it("explains a missing Twelve Data key and requests no prices for those markets", async () => {
    const eur = instrument({
      symbol: "EURUSD",
      display_name: "Euro / US Dollar",
      status: "not_configured",
      message: "Twelve Data API key is missing. Add SIGNALIQ_TWELVEDATA_API_KEY=<your key> to apps/api/.env and restart the API.",
      provider: "twelvedata",
      provider_symbol: "EUR/USD",
      source: tdSource,
      price_decimals: 5,
    });
    const fetchMock = vi.fn((url: string) => {
      if (url.endsWith("/markets")) return json(200, marketsBody([eur], false));
      return json(404, {});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<MarketsView />);

    const section = await screen.findByRole("region", { name: /EURUSD/ });
    const alert = within(section).getByRole("alert");
    expect(within(alert).getByText("Twelve Data API key missing")).toBeTruthy();
    expect(within(alert).getByText(/SIGNALIQ_TWELVEDATA_API_KEY/)).toBeTruthy();
    expect(screen.getByText("API key missing")).toBeTruthy(); // providers panel
    expect(fetchMock.mock.calls.map((c) => String(c[0])).some((u) => u.includes("/EURUSD/"))).toBe(false);
  });

  it("shows a closed market honestly, with the last price and Twelve Data usage", async () => {
    const eur = instrument({
      symbol: "EURUSD",
      display_name: "Euro / US Dollar",
      provider: "twelvedata",
      provider_symbol: "EUR/USD",
      source: tdSource,
      market: CLOSED,
      last_candle_at: "2026-11-27T21:00:00.000Z",
      price_ttl_seconds: 60,
      price_decimals: 5,
      contract_size: 100000,
      contract_size_source: "override",
    });
    const fetchMock = vi.fn((url: string) => {
      if (url.endsWith("/markets")) return json(200, marketsBody([eur]));
      if (url.endsWith("/price"))
        return json(200, {
          symbol: "EURUSD", provider_symbol: "EUR/USD", price: 1.08585,
          fetched_at: "2026-11-28T12:00:00.000Z", fetched_at_ms: 1, cached: true, age_seconds: 3,
          source: tdSource, market: CLOSED,
        });
      if (url.endsWith("/coverage")) return json(200, { ...coverage("EURUSD"), market: CLOSED });
      return json(404, {});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<MarketsView />);

    const section = await screen.findByRole("region", { name: /EURUSD/ });
    expect(within(section).getByText("Market closed")).toBeTruthy();
    expect(await within(section).findByText("1.08585")).toBeTruthy(); // 5 decimals, not 1.09
    expect(within(section).getAllByText(WEEKEND_NOTE).length).toBeGreaterThan(0);
    expect(within(section).getByText("2026-11-27 21:00 UTC")).toBeTruthy(); // last candle
    expect(within(section).getByText("(your override)")).toBeTruthy();
    expect(screen.getByLabelText("Twelve Data usage today").textContent).toMatch(/61 \/ 800 requests today/);
    // Closed market: the price is fetched once and not polled.
    expect(fetchMock.mock.calls.filter((c) => String(c[0]).endsWith("/price")).length).toBe(1);
  });
});
