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
      message: "No take-profit given. That's allowed; TP suggestions arrive in a later step.",
      field: "take_profits",
    },
  ],
  complete: false,
};

describe("SignalResult", () => {
  it("shows the parsed fields, risk and R:R for a valid signal", () => {
    render(<SignalResult result={valid} />);

    expect(screen.getByRole("heading", { name: "What I understood" })).toBeTruthy();
    expect(screen.getByText("Complete")).toBeTruthy();
    expect(screen.getByText("SELL STOP")).toBeTruthy();
    expect(screen.getByText("BTCUSD")).toBeTruthy();
    expect(screen.getByText("58,000.00")).toBeTruthy();
    expect(screen.getByText("59,400.00")).toBeTruthy();
    expect(screen.getByText("−$700.00")).toBeTruthy();
    expect(screen.getByText("+$1,400.00")).toBeTruthy();
    expect(screen.getByText("1:2.00")).toBeTruthy();
    expect(screen.getByText(/Assumed contract size/)).toBeTruthy();
    expect(screen.getByText(/arrives in Step 3/)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows errors in an alert and marks the signal unusable", () => {
    render(<SignalResult result={invalid} />);

    expect(screen.getByText("Can't use yet")).toBeTruthy();
    const alert = screen.getByRole("alert");
    expect(within(alert).getByText("Errors")).toBeTruthy();
    expect(within(alert).getByText(/No stop-loss found/)).toBeTruthy();
    expect(screen.getByText("not calculated")).toBeTruthy();
    expect(screen.getByText("None given")).toBeTruthy();
    expect(screen.getByText(/TP suggestions arrive in a later step/)).toBeTruthy();
    expect(screen.queryByText("Complete")).toBeNull();
  });
});
