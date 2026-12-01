import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { MarketsView } from "./markets-view";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// TEST FIXTURES: API response shapes only. No prices are included.
const markets = {
  provider: {
    name: "binance",
    base_url: "https://api.binance.com",
    last_success_at: null,
    last_error_code: null,
    last_error_message: null,
    last_error_at: null,
  },
  instruments: [
    {
      symbol: "BTCUSD",
      display_name: "Bitcoin / US Dollar",
      status: "connected",
      message: null,
      provider_symbol: "BTCUSDT",
      source: {
        provider: "binance",
        market: "spot",
        quote_currency: "USDT",
        label: "Binance spot, USDT",
        caveat: "Binance spot price in USDT. It can differ from your broker's CFD price.",
      },
      timeframes: ["M5", "M15", "H1", "H4", "D1"],
    },
    {
      symbol: "XAUUSD",
      display_name: "Gold / US Dollar",
      status: "not_connected",
      message: "Not connected yet.",
      provider_symbol: null,
      source: null,
      timeframes: [],
    },
  ],
};

const emptyCoverage = {
  symbol: "BTCUSD",
  provider_symbol: "BTCUSDT",
  source: markets.instruments[0].source,
  timeframes: ["M5", "M15", "H1", "H4", "D1"].map((timeframe) => ({
    timeframe,
    count: 0,
    first_open_time: null,
    last_open_time: null,
    first_open_at: null,
    last_open_at: null,
    missing_candles: 0,
    ranges: 0,
  })),
};

const json = (status: number, body: unknown) =>
  Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    }),
  );

describe("MarketsView", () => {
  it("shows a provider error instead of a price, never a placeholder value", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.endsWith("/markets")) return json(200, markets);
        if (url.endsWith("/price"))
          return json(503, {
            error: {
              code: "provider_rate_limited",
              message: "Binance rate-limited this IP (HTTP 429). Try again in 45s.",
              request_id: "test",
            },
          });
        if (url.endsWith("/coverage")) return json(200, emptyCoverage);
        return json(404, {});
      }),
    );

    render(<MarketsView />);

    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Market data provider error")).toBeTruthy();
    expect(within(alert).getByText(/rate-limited this IP/)).toBeTruthy();
    expect(screen.getByText("Price unavailable")).toBeTruthy();
    // No number rendered in place of the missing price.
    const section = screen.getByRole("region", { name: /BTCUSD/ });
    expect(section.textContent).not.toMatch(/\d{1,3}(,\d{3})+\.\d{2}/);
    // Unconnected instruments are listed honestly.
    expect(screen.getByText("XAUUSD")).toBeTruthy();
    expect(screen.getAllByText("No data yet").length).toBe(1);
  });

  it("shows API offline when the API cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    render(<MarketsView />);
    expect(await screen.findByText("API offline")).toBeTruthy();
  });
});
