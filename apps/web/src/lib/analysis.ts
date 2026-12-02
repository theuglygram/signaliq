import { API_URL } from "@/lib/config";
import type { Source } from "@/lib/markets";
import type { ParsedSignal } from "@/lib/signals";

export type CheckStatus = "good" | "caution" | "bad" | "info";

export type Check = {
  id: string;
  title: string;
  status: CheckStatus;
  message: string;
  data: Record<string, unknown>;
};

export type CandleRange = {
  count: number;
  first_open_time: number | null;
  last_open_time: number | null;
  first_open_at: string | null;
  last_open_at: string | null;
  missing_candles: number;
};

export type IndicatorValues = Record<
  | "close"
  | "ema_fast"
  | "ema_mid"
  | "ema_slow"
  | "rsi"
  | "macd"
  | "macd_signal"
  | "macd_hist"
  | "atr"
  | "bb_upper"
  | "bb_middle"
  | "bb_lower"
  | "bb_percent_b"
  | "volume_ratio",
  number | null
>;

export type TimeframeAnalysis = {
  timeframe: string;
  trend: "up" | "down" | "sideways" | "insufficient_data";
  reasons: string[];
  structure: string;
  indicators: IndicatorValues;
  candles: CandleRange;
};

export type Level = {
  price: number;
  touches: number;
  distance: number;
  distance_atr: number | null;
  last_touch_at: string | null;
  timeframes: string[];
};


// ---- Step 5: odds and suggestions (historical hit rates, never predictions) ----

export type ReplayTimeframe = "M15" | "H1" | "H4";
export const REPLAY_TIMEFRAMES: ReplayTimeframe[] = ["M15", "H1", "H4"];

export type Interval = { low: number; high: number };

export type HitStats = {
  n: number;
  n_eff: number;
  hits: number;
  hit_rate: number | null;
  hit_ci: Interval;
  loss_rate: number | null;
  timeout_rate: number | null;
  break_even: number;
  reward_risk: number;
  ev_r: number | null;
  ev_r_ci: Interval | null;
  ev_usd: number | null;
  /** Exact EV breakdown: ev_r = ev_from_tp + ev_from_sl + ev_from_timeout. */
  timeout_mean_r: number | null;
  ev_from_tp: number | null;
  ev_from_sl: number | null;
  ev_from_timeout: number | null;
  median_bars: number | null;
  median_bars_to_hit: number | null;
  ambiguous_share: number | null;
  mean_mfe_r: number | null;
  mean_mae_r: number | null;
  too_few: boolean;
};

export type ExitLevel = {
  label: string;
  kind: "tp" | "r" | "atr" | "level";
  price: number;
  distance: number;
  distance_atr: number;
  reward_risk: number;
  profit_usd: number | null;
  stats: HitStats;
  not_distinguishable: boolean;
  best_ev: boolean;
};

export type VerdictLabel = "above_break_even" | "near_break_even" | "below_break_even" | "not_available";

export type OddsReport = {
  available: boolean;
  reason: string | null;
  error_code: string | null;
  disclaimer: string;
  spread_note: string;
  policy_note: string | null;
  params: {
    timeframe: string;
    horizon_bars: number;
    trigger_window_bars: number | null;
    atr_now: number;
    entry: number;
    stop_loss: number;
    sl_distance: number;
    sl_atr: number;
    entry_distance_atr: number | null;
    spread_points: number;
    spread_included: boolean;
    stop_fill_bar_policy: "close_beyond_sl" | "conservative";
    risk_usd: number | null;
    analyzed_at: string;
    candles: {
      timeframe: string;
      count: number;
      first_open_at: string | null;
      last_open_at: string | null;
      first_open_time: number | null;
      last_open_time: number | null;
    };
    config: Record<string, unknown>;
  } | null;
  reference_target: ExitLevel | null;
  baseline: HitStats | null;
  conditional: {
    available: boolean;
    trend_state: string;
    trend_timeframe: string;
    matching_trials: number;
    stats: HitStats | null;
    reason: string | null;
    used_in_verdict: boolean;
  } | null;
  pending: {
    order_type: string;
    entry_distance_atr: number;
    trigger_window_bars: number;
    n_opportunities: number;
    n_eff: number;
    n_triggered: number;
    p_triggered: number | null;
    p_triggered_ci: Interval;
    combined_hit_rate: number | null;
    combined_hit_ci: Interval;
    combined_ev_r: number | null;
    combined_ev_usd: number | null;
  } | null;
  exit_levels: ExitLevel[];
  verdict: { label: VerdictLabel; basis: string; reference: string; reasons: string[] } | null;
  validation: {
    available: boolean;
    summary: string;
    test_setups: number | null;
    calibration_error: number | null;
    brier: number | null;
    brier_naive: number | null;
    conditional_beats_baseline: boolean | null;
    trend_note: string | null;
    endpoint: string;
  } | null;
  timings_ms: Record<string, number>;
};

export type ActionLabel =
  | "take_as_given"
  | "take_with_changes"
  | "wait_for_better_entry"
  | "no_measurable_edge"
  | "skip";

export type Alternative = {
  kind: "original" | "sl" | "entry";
  label: string;
  description: string;
  order_type: string;
  entry: number;
  stop_loss: number;
  target: number;
  sl_distance_atr: number;
  stats: HitStats;
  p_triggered: number | null;
  p_triggered_ci: Interval | null;
  ev_r: number | null;
  ev_r_ci: Interval | null;
  ev_usd_equal_risk: number | null;
  risk_usd_at_signal_lot: number | null;
  recommended_lot: number | null;
  delta_ev_r: number | null;
  delta_hit_rate: number | null;
  train_ev_r: number | null;
  test_ev_r: number | null;
  held_out: boolean | null;
  meaningful: boolean;
  verdict: VerdictLabel;
  note: string | null;
};

export type SuggestionsReport = {
  available: boolean;
  reason: string | null;
  action: ActionLabel | null;
  action_label: string | null;
  level: number | null;
  changes: string[];
  reasons: string[];
  disclaimer: string;
  holdout_split_at: string | null;
  alternatives: Alternative[];
};

export type AnalysisReport = {
  analyzed: boolean;
  reason: string | null;
  disclaimer: string;
  parsed: ParsedSignal;
  price: {
    symbol: string;
    provider_symbol: string;
    value: number;
    fetched_at: string;
    cached: boolean;
    source: Source;
  } | null;
  timeframes: TimeframeAnalysis[];
  levels: {
    reference_timeframe: string;
    reference_atr: number | null;
    tolerance: number | null;
    above: Level[];
    below: Level[];
  } | null;
  checks: Check[];
  odds?: OddsReport | null;
  suggestions?: SuggestionsReport | null;
  reproducibility: {
    analyzed_at: string;
    analyzed_at_ms: number;
    provider: string;
    price_fetched_at: string | null;
    candles: Record<string, CandleRange>;
    config: Record<string, unknown>;
  } | null;
};

export type AnalyzeFailure =
  | { kind: "offline"; message: string }
  | { kind: "rejected"; message: string }
  | { kind: "not_connected"; message: string; parsed: ParsedSignal | null }
  | { kind: "provider"; message: string }
  | { kind: "server"; message: string };

export class AnalyzeError extends Error {
  constructor(public readonly failure: AnalyzeFailure) {
    super(failure.message);
    this.name = "AnalyzeError";
  }
}

type ErrorBody = {
  error?: {
    code?: string;
    message?: string;
    details?: { msg?: string }[] | { parsed?: ParsedSignal; symbol?: string };
  };
};

export type AnalyzeOptions = { timeframe?: ReplayTimeframe; horizonBars?: number };

export async function analyzeSignal(
  text: string,
  signal?: AbortSignal,
  options: AnalyzeOptions = {},
): Promise<AnalysisReport> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}/signals/analyze`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        text,
        timeframe: options.timeframe ?? "H1",
        ...(options.horizonBars ? { horizon_bars: options.horizonBars } : {}),
      }),
      cache: "no-store",
      signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new AnalyzeError({
      kind: "offline",
      message: `Can't reach the API at ${API_URL}. Start it (scripts\\dev.ps1) and try again.`,
    });
  }
  if (res.ok) return (await res.json()) as AnalysisReport;

  let body: ErrorBody = {};
  try {
    body = (await res.json()) as ErrorBody;
  } catch {
    // ignore non-JSON bodies
  }
  const code = body.error?.code ?? "";
  const details = body.error?.details;
  const message = body.error?.message ?? `Request failed (HTTP ${res.status}).`;

  if (code === "market_not_connected") {
    const parsed = details && !Array.isArray(details) ? (details.parsed ?? null) : null;
    throw new AnalyzeError({ kind: "not_connected", message, parsed });
  }
  if (code.startsWith("provider_")) throw new AnalyzeError({ kind: "provider", message });
  if (res.status < 500) {
    const detail = Array.isArray(details) ? details[0]?.msg : undefined;
    throw new AnalyzeError({ kind: "rejected", message: detail ?? message });
  }
  throw new AnalyzeError({ kind: "server", message });
}
