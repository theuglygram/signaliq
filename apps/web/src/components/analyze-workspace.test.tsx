import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AnalyzeWorkspace } from "./analyze-workspace";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function paste(text: string) {
  fireEvent.change(screen.getByLabelText("Trading signal"), { target: { value: text } });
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

  it("shows a loading state, then the parsed result", async () => {
    let resolve!: (r: Response) => void;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((r) => (resolve = r))));
    render(<AnalyzeWorkspace />);
    paste("SELL STOP BTCUSD entry 58000 SL 59400 lot 0.5");
    fireEvent.click(screen.getByRole("button", { name: "Analyze" }));

    expect(await screen.findByText("Reading signal…")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Analyzing…" }) as HTMLButtonElement).disabled).toBe(
      true,
    );

    resolve(
      new Response(
        JSON.stringify({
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
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );

    expect(await screen.findByText("−$700.00")).toBeTruthy();
    expect(screen.getByText("Ready for analysis")).toBeTruthy();
  });
});
