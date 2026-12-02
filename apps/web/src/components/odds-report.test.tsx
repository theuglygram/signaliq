import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type {
  ActionLabel,
  Alternative,
  ExitLevel,
  HitStats,
  OddsReport,
  SuggestionsReport,
} from "@/lib/analysis";

import { OddsSection, SuggestionsSection } from "./odds-report";

afterEach(cleanup);

// TEST FIXTURES: response shapes for the UI only. Not market data, not results.

function stats(over: Partial<HitStats> = {}): HitStats {
  return {
    n: 9_000, n_eff: 450, hits: 3_600, hit_rate: 0.4, hit_ci: { low: 0.355, high: 0.446 },
    loss_rate: 0.55, timeout_rate: 0.05, break_even: 1 / 3, reward_risk: 2, ev_r: 0.15,
    ev_r_ci: { low: 0.02, high: 0.28 }, ev_usd: 105,
    timeout_mean_r: -2.0, ev_from_tp: 0.8, ev_from_sl: -0.55, ev_from_timeout: -0.1,
    median_bars: 9, median_bars_to_hit: 12,
    ambiguous_share: 0.01, mean_mfe_r: 1.1, mean_mae_r: 0.7, too_few: false, ...over,
  };
}

function level(label: string, kind: ExitLevel["kind"], over: Partial<ExitLevel> = {}): ExitLevel {
  return {
    label, kind, price: 55_200, distance: 2_800, distance_atr: 5.8, reward_risk: 2,
    profit_usd: 1_400, stats: stats(), not_distinguishable: false, best_ev: false, ...over,
  };
}

function odds(over: Partial<OddsReport> = {}): OddsReport {
  const tp = level("TP1", "tp");
  return {
    available: true, reason: null, error_code: null,
    disclaimer: "Historical hit rate of similar setups, not a prediction.",
    spread_note: "Spread and slippage not included.",
    policy_note: "Stop orders: on the fill bar the stop-loss counts only if the bar closes beyond it (policy close_beyond_sl).",
    params: {
      timeframe: "H1", horizon_bars: 48, trigger_window_bars: 24, atr_now: 480, entry: 58_000,
      stop_loss: 59_400, sl_distance: 1_400, sl_atr: 2.9, entry_distance_atr: 5.4, spread_points: 0,
      spread_included: false, stop_fill_bar_policy: "close_beyond_sl", risk_usd: 700, analyzed_at: "2026-12-02T10:00:00.000Z",
      candles: { timeframe: "H1", count: 10_000, first_open_at: "2025-10-11T06:00:00.000Z",
        last_open_at: "2026-12-02T09:00:00.000Z", first_open_time: 1, last_open_time: 2 },
      config: {},
    },
    reference_target: tp,
    baseline: tp.stats,
    conditional: {
      available: true, trend_state: "with", trend_timeframe: "H1", matching_trials: 2_100,
      stats: stats({ hit_rate: 0.43 }), used_in_verdict: false,
      reason: "Trend context adds no measurable information here (walk-forward validation), so the verdict relies on the baseline.",
    },
    pending: {
      order_type: "SELL_STOP", entry_distance_atr: 5.4, trigger_window_bars: 24, n_opportunities: 9_900,
      n_eff: 300, n_triggered: 900, p_triggered: 0.09, p_triggered_ci: { low: 0.07, high: 0.12 },
      combined_hit_rate: 0.036, combined_hit_ci: { low: 0.02, high: 0.05 }, combined_ev_r: 0.013, combined_ev_usd: 9.1,
    },
    exit_levels: [tp, level("1R", "r", { best_ev: true }), level("3R", "r", { not_distinguishable: true })],
    verdict: {
      label: "above_break_even", basis: "baseline", reference: "TP1",
      reasons: ["At TP1 (2.00R) similar setups overall reached the target before the stop 40% of the time."],
    },
    validation: {
      available: true, summary: "Estimate check: predicted vs realised within 1.3 points over 4,000 test setups",
      test_setups: 4_000, calibration_error: 0.013, brier: 0.208, brier_naive: 0.212,
      conditional_beats_baseline: false, trend_note: "Trend context adds no measurable information here.",
      endpoint: "/odds/validation/BTCUSD?timeframe=H1",
    },
    timings_ms: {},
    ...over,
  };
}

function alt(kind: Alternative["kind"], label: string, over: Partial<Alternative> = {}): Alternative {
  return {
    kind, label, description: `${label} description`, order_type: "MARKET", entry: 100, stop_loss: 98,
    target: 104, sl_distance_atr: 1, stats: stats(), p_triggered: null, p_triggered_ci: null, ev_r: 0.1,
    ev_r_ci: null, ev_usd_equal_risk: 70, risk_usd_at_signal_lot: 700, recommended_lot: null,
    delta_ev_r: null, delta_hit_rate: null, train_ev_r: 0.1, test_ev_r: 0.1, held_out: null,
    meaningful: false, verdict: "above_break_even", note: null, ...over,
  };
}

function suggestions(action: ActionLabel, over: Partial<SuggestionsReport> = {}): SuggestionsReport {
  const labels: Record<ActionLabel, string> = {
    take_as_given: "Take as given", take_with_changes: "Take with changes",
    wait_for_better_entry: "Wait for a better entry", no_measurable_edge: "No measurable edge either way",
    skip: "Skip",
  };
  return {
    available: true, reason: null, action, action_label: labels[action], level: null, changes: [],
    reasons: ["As given: hit rate 40% (range 36-45%) vs break-even 33%, average +0.15R per signal."],
    disclaimer: "Based on historical hit rates, not a prediction.",
    holdout_split_at: "2026-08-01T00:00:00.000Z",
    alternatives: [
      alt("original", "As given"),
      alt("sl", "SL 2 ATR", { recommended_lot: 0.35, held_out: false, delta_ev_r: 0.02 }),
    ],
    ...over,
  };
}

describe("OddsSection", () => {
  it("shows a with-TP result: hit rate with range, n, break-even, fill rate, verdict, validation", () => {
    render(<OddsSection odds={odds()} decimals={2} />);
    const region = screen.getByRole("region", { name: "Odds (historical)" });
    expect(within(region).getByRole("note").textContent).toBe(
      "Historical hit rate of similar setups, not a prediction. Spread and slippage not included.",
    );
    expect(within(region).getByText(/95% range 36%–45% · break-even 33%/)).toBeTruthy();
    expect(within(region).getByText(/n 9,000 · n_eff 450/)).toBeTruthy();
    expect(within(region).getByText(/\(\+\$105\.00 at your lot\)/)).toBeTruthy();
    expect(within(region).getByText(/Order filled in/).textContent).toMatch(/9%.*within 24 bars/);
    expect(within(region).getByText("Above break-even")).toBeTruthy();
    expect(within(region).getByTestId("validation-line").textContent).toMatch(
      /within 1\.3 points over 4,000 test setups.*Trend context adds no measurable information here/,
    );
    expect(region.textContent).not.toMatch(/will win|probability of winning/i);
  });

  it("shows the EV breakdown for every estimate and the stop-fill policy", () => {
    render(<OddsSection odds={odds()} decimals={2} />);
    const region = screen.getByRole("region", { name: "Odds (historical)" });
    const breakdowns = within(region).getAllByTestId("ev-breakdown");
    // Headline estimate and the trend-matched estimate.
    expect(breakdowns.length).toBe(2);
    expect(breakdowns[0].textContent).toMatch(
      /target 40% × 2\.00R − stop 55% × 1R \+ open at\s+horizon 5% × -2\.00R = \+0\.15R/,
    );
    expect(breakdowns[0].textContent).toMatch(/Break-even 33% assumes every trade that misses the target loses 1R/);
    expect(within(region).getByTestId("policy-note").textContent).toMatch(/policy close_beyond_sl/);
    // Exit table rows show stop / open shares and the open trades' average R.
    const table = within(region).getByRole("table", { name: "Exit levels" });
    expect(within(table).getAllByText("55% / 5% (-2.00R)").length).toBe(3);
  });

  it("shows the exit-level table with the best-EV level and break-even flags", () => {
    const noTp = odds({
      reference_target: level("2R", "r"),
      exit_levels: [
        level("1R", "r"), level("1.5R", "r"), level("2R", "r", { best_ev: true }), level("3R", "r", { not_distinguishable: true }),
        level("1 ATR", "atr"), level("2 ATR", "atr"), level("3 ATR", "atr"), level("Support (3 touches)", "level"),
      ],
      pending: null,
    });
    render(<OddsSection odds={noTp} decimals={2} />);
    const table = screen.getByRole("table", { name: "Exit levels" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => (r as HTMLTableRowElement).cells[0].textContent)).toEqual([
      "1R", "1.5R", "2R", "3R", "1 ATR", "2 ATR", "3 ATR", "Support (3 touches)",
    ]);
    const best = rows.filter((r) => r.getAttribute("data-best"));
    expect(best.map((r) => (r as HTMLTableRowElement).cells[0].textContent)).toEqual(["2R"]);
    expect(within(rows[3]).getByText("not distinguishable from break-even")).toBeTruthy();
    expect(within(rows[0]).getByText("+$1,400.00")).toBeTruthy();
  });

  it("says 'too few similar cases' instead of a number", () => {
    const few = stats({ n: 12, n_eff: 1, too_few: true, hit_rate: 0.5 });
    render(
      <OddsSection
        odds={odds({
          baseline: few,
          conditional: {
            available: false, trend_state: "against", trend_timeframe: "H1", matching_trials: 12, stats: null,
            used_in_verdict: false,
            reason: "Too few similar cases: only 12 past trades had the same trend state (against); at least 100 are needed. Showing the baseline only.",
          },
          verdict: { label: "not_available", basis: "none", reference: "TP1", reasons: ["Too few similar cases (12) to judge this setup."] },
        })}
        decimals={2}
      />,
    );
    expect(screen.getByText("Too few similar cases (12).")).toBeTruthy();
    expect(screen.getByText(/only 12 past trades had the same trend state/)).toBeTruthy();
    expect(screen.getByText("Not enough history")).toBeTruthy();
    expect(screen.queryByText(/95% range 36%/)).toBeNull();
  });

  it("explains when the odds could not be computed, keeping the note", () => {
    render(
      <OddsSection
        odds={odds({ available: false, reason: "Could not load the H1 history needed for the odds: The daily twelvedata request budget is used up.", error_code: "provider_daily_limit", params: null, baseline: null })}
        decimals={2}
      />,
    );
    expect(screen.getByRole("alert").textContent).toMatch(/Odds not available.*budget is used up/);
    expect(screen.getByRole("note")).toBeTruthy();
  });
});

describe("SuggestionsSection", () => {
  it.each([
    ["take_as_given", "Take as given"],
    ["take_with_changes", "Take with changes"],
    ["wait_for_better_entry", "Wait for a better entry"],
    ["no_measurable_edge", "No measurable edge either way"],
    ["skip", "Skip"],
  ] as const)("shows the %s banner with reasons and the disclaimer", (action, label) => {
    const extra: Partial<SuggestionsReport> =
      action === "wait_for_better_entry"
        ? { level: 95.5, changes: ["Limit buy at EMA50 95.50, same SL distance, same target"] }
        : action === "take_with_changes"
          ? { changes: ["SL fixed at 2 ATR from the entry (lot 0.35 keeps the same $ risk)"] }
          : {};
    render(<SuggestionsSection suggestions={suggestions(action, extra)} decimals={2} />);
    const banner = screen.getByRole("status");
    expect(banner.getAttribute("data-action")).toBe(action);
    expect(within(banner).getByText(label, { exact: false })).toBeTruthy();
    expect(within(banner).getByText("Based on historical hit rates, not a prediction.")).toBeTruthy();
    if (action === "wait_for_better_entry") expect(within(banner).getByText("at 95.50")).toBeTruthy();
    if (action === "take_with_changes") expect(within(banner).getByText(/lot 0\.35 keeps the same \$ risk/)).toBeTruthy();
  });

  it("lists alternatives with deltas, held-out column and the equal-risk lot", () => {
    render(<SuggestionsSection suggestions={suggestions("take_as_given")} decimals={2} />);
    const table = screen.getByRole("table", { name: "Alternatives" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows[0].textContent).toMatch(/As given/);
    expect(rows[1].textContent).toMatch(/SL 2 ATR.*\+0\.02R.*0\.35.*no.*No clear difference/);
    // Each alternative shows its own EV breakdown.
    expect(within(rows[1]).getByTestId("ev-breakdown").textContent).toMatch(/= \+0\.15R/);
  });
});
