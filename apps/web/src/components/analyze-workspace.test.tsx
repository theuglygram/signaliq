import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AnalysisReport, Check } from "@/lib/analysis";
import type { ParsedSignal } from "@/lib/signals";

import { AnalyzeWorkspace } from "./analyze-workspace";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function paste(text: string) {
  fireEvent.change(screen.getByLabelText("Trading signal"), { target: { value: text } });
}

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

// ---- TEST FIXTURES: response shapes for the UI only. Not market data. ----

const parsed: ParsedSignal = {
  direction: "SELL",
  order_type: "SELL_STOP",
  instrument: {
    symbol: "BTCUSD",
    display_name: "Bitcoin / US Dollar",
    price_decimals: 2,
    contract_size: 1,
    contract_size_assumed: true,
  },
  lot_size: 0.5,
  entry: 58000,
  entry_source: "stated",
  entry_resolved_price: null,
  entry_range: null,
  stop_loss: 59400,
  take_profits: [],
  risk_points: 1400,
  risk_usd: 700,
  errors: [],
  warnings: [],
  notes: [],
  complete: true,
};

const check = (id: string, status: Check["status"], message: string): Check => ({
  id,
  title: id,
  status,
  message,
  data: { atr: 2.91 },
});

function report(checks: Check[]): AnalysisReport {
  const candles = {
    count: 1000,
    first_open_time: 1,
    last_open_time: 2,
    first_open_at: "2026-10-20T22:00:00.000Z",
    last_open_at: "2026-12-01T13:00:00.000Z",
    missing_candles: 0,
  };
  return {
    analyzed: true,
    reason: null,
    disclaimer:
      "These are facts about the setup, not a probability. The odds estimate arrives in Step 5.",
    parsed,
    price: {
      symbol: "BTCUSD",
      provider_symbol: "BTCUSDT",
      value: 60000,
      fetched_at: "2026-12-01T14:00:00.000Z",
      cached: false,
      source: {
        provider: "binance",
        market: "spot",
        quote_currency: "USDT",
        label: "Binance spot, USDT",
        caveat: "Binance spot price in USDT. It can differ from your broker's CFD price.",
      },
    },
    timeframes: ["M15", "H1", "H4", "D1"].map((timeframe) => ({
      timeframe,
      trend: timeframe === "D1" ? "down" : "sideways",
      reasons: [`${timeframe} reason`],
      structure: "range",
      indicators: {
        close: 1, ema_fast: 1, ema_mid: 1, ema_slow: 1, rsi: 55, macd: 0, macd_signal: 0,
        macd_hist: 0, atr: 480, bb_upper: 1, bb_middle: 1, bb_lower: 1, bb_percent_b: 0.5,
        volume_ratio: 1,
      },
      candles,
    })),
    levels: {
      reference_timeframe: "H1",
      reference_atr: 480,
      tolerance: 240,
      above: [{ price: 61000, touches: 7, distance: 1000, distance_atr: 2.08, last_touch_at: null, timeframes: ["H1"] }],
      below: [{ price: 57800, touches: 3, distance: 2200, distance_atr: 4.58, last_touch_at: null, timeframes: ["H1", "H4"] }],
    },
    checks,
    reproducibility: {
      analyzed_at: "2026-12-01T14:00:00.000Z",
      analyzed_at_ms: 1,
      provider: "binance",
      price_fetched_at: "2026-12-01T14:00:00.000Z",
      candles: { H1: candles },
      config: { sl_tight_atr: 1 },
    },
  };
}

describe("AnalyzeWorkspace", () => {
  it("keeps Analyze disabled until text is entered", () => {
    render(<AnalyzeWorkspace />);
    const button = screen.getByRole("button", { name: "Analyze" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    paste("   ");
    expect(button.disabled).toBe(true);
    paste("SELL BTCUSD entry 58000 SL 59400");
    expect(button.disabled).toBe(false);
  });

  it("shows an API offline message when the request cannot be sent", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    render(<AnalyzeWorkspace />);
    paste("SELL BTCUSD entry 58000 SL 59400");
    fireEvent.click(screen.getByRole("button", { name: "Analyze" }));

    expect(await screen.findByText("API offline")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toMatch(/Can't reach the API/);
  });

  it("shows loading, then a good report with the disclaimer, price, trends and checks", async () => {
    let resolve!: (r: Response) => void;
    const fetchMock = vi.fn(() => new Promise<Response>((r) => (resolve = r)));
    vi.stubGlobal("fetch", fetchMock);
    render(<AnalyzeWorkspace />);
    paste("Sell stop order, Lot size: 0.5, BTC/USD, Entry: 58000, SL: 59400");
    fireEvent.click(screen.getByRole("button", { name: "Analyze" }));

    expect(await screen.findByText("Reading signal and market data…")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Analyzing…" }) as HTMLButtonElement).disabled).toBe(true);
    expect(String((fetchMock.mock.calls[0] as unknown[])[0])).toMatch(/\/signals\/analyze$/);

    resolve(
      json(200, report([check("order_validity", "good", "SELL STOP at 58,000.00 is below the live price: valid.")])),
    );

    expect(
      await screen.findByText(
        "These are facts about the setup, not a probability. The odds estimate arrives in Step 5.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Binance spot, USDT")).toBeTruthy();
    expect(screen.getByText(/differ from your broker's CFD price/)).toBeTruthy();
    expect(screen.getByText("−$700.00")).toBeTruthy(); // "What I understood" still shown
    const trends = screen.getByRole("region", { name: "Trend by timeframe" });
    expect(within(trends).getByText("D1 reason")).toBeTruthy();
    const checks = screen.getByRole("region", { name: "Setup checks" });
    const item = within(checks).getByText(/is below the live price: valid/).closest("li")!;
    expect(item.getAttribute("data-status")).toBe("good");
    expect(within(item).getByText("Good")).toBeTruthy();
    expect(within(item).getByText("2.91")).toBeTruthy(); // the numbers behind the check
  });

  it("styles a bad check as bad", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        json(
          200,
          report([
            check("order_validity", "bad", "A SELL STOP must be below the current price."),
            check("sl_placement", "caution", "SL is in front of the swing high."),
          ]),
        ),
      ),
    );
    render(<AnalyzeWorkspace />);
    paste("Sell stop BTCUSD entry 62000 SL 63000 lot 0.5");
    fireEvent.click(screen.getByRole("button", { name: "Analyze" }));

    const bad = (await screen.findByText(/must be below the current price/)).closest("li")!;
    expect(bad.getAttribute("data-status")).toBe("bad");
    expect(within(bad).getByText("Bad").className).toMatch(/text-down/);
    const caution = screen.getByText(/in front of the swing high/).closest("li")!;
    expect(caution.getAttribute("data-status")).toBe("caution");
    expect(screen.getByText(/1 caution · 1 bad/)).toBeTruthy();
  });

  it("shows the parse result and a clear notice for an unsupported instrument", async () => {
    const gold: ParsedSignal = {
      ...parsed,
      direction: "BUY",
      order_type: "MARKET",
      instrument: {
        symbol: "XAUUSD",
        display_name: "Gold / US Dollar",
        price_decimals: 2,
        contract_size: 100,
        contract_size_assumed: true,
      },
      lot_size: 0.1,
      entry: null,
      entry_source: "market_pending",
      stop_loss: 3585,
      risk_points: null,
      risk_usd: null,
    };
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        json(501, {
          error: {
            code: "market_not_connected",
            message: "Market data for XAUUSD is not connected yet. Only BTCUSD and ETHUSD have data for now.",
            request_id: "test",
            details: { symbol: "XAUUSD", parsed: gold },
          },
        }),
      ),
    );
    render(<AnalyzeWorkspace />);
    paste("Buy/Long Gold, Market order, Lot: 0.1, SL: 3585");
    fireEvent.click(screen.getByRole("button", { name: "Analyze" }));

    expect(await screen.findByText("Market data not connected yet")).toBeTruthy();
    expect(screen.getByText(/XAUUSD is not connected yet/)).toBeTruthy();
    // What was understood is still shown, and no market report is invented.
    expect(screen.getByText("Current market price (read when analysed)")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Setup checks" })).toBeNull();
    expect(screen.queryByText(/not a probability/)).toBeNull();
  });

  it("explains when the signal could not be analysed", async () => {
    const withErrors: ParsedSignal = {
      ...parsed,
      stop_loss: null,
      complete: false,
      errors: [{ code: "missing_stop_loss", message: "No stop-loss found.", field: "stop_loss" }],
    };
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        json(200, { ...report([]), analyzed: false, reason: "The signal has errors.", parsed: withErrors, price: null, checks: [] }),
      ),
    );
    render(<AnalyzeWorkspace />);
    paste("SELL STOP BTCUSD entry 58000 lot 0.5");
    fireEvent.click(screen.getByRole("button", { name: "Analyze" }));

    expect(await screen.findByText("Not analysed")).toBeTruthy();
    expect(screen.getByText("The signal has errors.")).toBeTruthy();
    expect(screen.getByText("No stop-loss found.")).toBeTruthy();
  });
});
