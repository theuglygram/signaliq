import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { ParsedSignal } from "@/lib/signals";

import { SignalResult } from "./signal-result";

afterEach(cleanup);

const btc = {
  symbol: "BTCUSD",
  display_name: "Bitcoin / US Dollar",
  price_decimals: 2,
  contract_size: 1,
  contract_size_assumed: true,
};

// Shapes copied from real /signals/parse responses; these are parser outputs, not market data.
const valid: ParsedSignal = {
  direction: "SELL",
  order_type: "SELL_STOP",
  instrument: btc,
  lot_size: 0.5,
  entry: 58000,
  entry_source: "stated",
  entry_resolved_price: null,
  entry_range: null,
  stop_loss: 59400,
  take_profits: [
    { index: 1, price: 55200, reward_points: 2800, reward_usd: 1400, risk_reward: 2 },
  ],
  risk_points: 1400,
  risk_usd: 700,
  errors: [],
  warnings: [],
  notes: [],
  complete: true,
};

const invalid: ParsedSignal = {
  direction: "SELL",
  order_type: "SELL_STOP",
  instrument: btc,
  lot_size: 0.5,
  entry: 58000,
  entry_source: "stated",
  entry_resolved_price: null,
  entry_range: null,
  stop_loss: null,
  take_profits: [],
  risk_points: null,
  risk_usd: null,
  errors: [
    {
      code: "missing_stop_loss",
      message: "No stop-loss found. A signal without a stop-loss cannot be assessed.",
      field: "stop_loss",
    },
  ],
  warnings: [],
  notes: [
    {
      code: "missing_take_profit",
      message:
        "No take-profit given. You'll choose your own exit; the analysis will show the odds and profit at a range of exit levels.",
      field: "take_profits",
    },
  ],
  complete: false,
};

// Shape of the real response for "Buy/Long Gold, Market order, Lot: 0.1, SL: 3585".
const marketPending: ParsedSignal = {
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
  entry_resolved_price: null,
  entry_range: null,
  stop_loss: 3585,
  take_profits: [],
  risk_points: null,
  risk_usd: null,
  errors: [],
  warnings: [],
  notes: [
    {
      code: "market_entry_pending",
      message: "Market order: entry will be the live market price when analysed.",
      field: "entry",
    },
  ],
  complete: true,
};

describe("SignalResult", () => {
  it("shows the parsed fields, risk and R:R for a valid signal", () => {
    render(<SignalResult result={valid} />);

    expect(screen.getByRole("heading", { name: "What I understood" })).toBeTruthy();
    expect(screen.getByText("Ready for analysis")).toBeTruthy();
    expect(screen.getByText("SELL STOP")).toBeTruthy();
    expect(screen.getByText("BTCUSD")).toBeTruthy();
    expect(screen.getByText("58,000.00")).toBeTruthy();
    expect(screen.getByText("59,400.00")).toBeTruthy();
    expect(screen.getByText("−$700.00")).toBeTruthy();
    expect(screen.getByText("+$1,400.00")).toBeTruthy();
    expect(screen.getByText("1:2.00")).toBeTruthy();
    expect(screen.getByText(/Assumed contract size/)).toBeTruthy();
    expect(screen.getByText(/similar setups appear below/)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows errors in an alert and marks the signal unusable", () => {
    render(<SignalResult result={invalid} />);

    expect(screen.getByText("Can't use yet")).toBeTruthy();
    const alert = screen.getByRole("alert");
    expect(within(alert).getByText("Errors")).toBeTruthy();
    expect(within(alert).getByText(/No stop-loss found/)).toBeTruthy();
    expect(screen.getByText("not calculated")).toBeTruthy();
    expect(screen.getByText("None given: you choose your exit")).toBeTruthy();
    expect(screen.getByText(/You'll choose your own exit/)).toBeTruthy();
    expect(screen.queryByText("Ready for analysis")).toBeNull();
  });

  it("shows a market order without a price as ready, with the entry read live", () => {
    render(<SignalResult result={marketPending} />);

    expect(screen.getByText("Ready for analysis")).toBeTruthy();
    expect(screen.queryByText("Can't use yet")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("Current market price (read when analysed)")).toBeTruthy();
    expect(screen.getByText("calculated from live price")).toBeTruthy();
    expect(screen.queryByText("not calculated")).toBeNull();
    const noTp = screen.getByText("None given: you choose your exit");
    expect(noTp.className).not.toMatch(/text-down|text-warn/);
    expect(screen.getByText("MARKET BUY")).toBeTruthy();
    expect(screen.getByText("3,585.00")).toBeTruthy();
  });
});
