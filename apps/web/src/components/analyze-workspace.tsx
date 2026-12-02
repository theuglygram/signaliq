"use client";

import { useEffect, useRef, useState } from "react";

import { AnalysisReportView } from "@/components/analysis-report";
import { PanelShell, SignalResult } from "@/components/signal-result";
import {
  type AnalysisReport,
  AnalyzeError,
  type AnalyzeFailure,
  analyzeSignal,
  REPLAY_TIMEFRAMES,
  type ReplayTimeframe,
} from "@/lib/analysis";
import { MAX_SIGNAL_LENGTH } from "@/lib/signals";

type State =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "done"; report: AnalysisReport }
  | { status: "failed"; failure: AnalyzeFailure };

const FAILURE_TITLE: Record<AnalyzeFailure["kind"], string> = {
  offline: "API offline",
  rejected: "Not accepted",
  not_connected: "Market data not connected yet",
  provider: "Market data provider error",
  server: "Server error",
};

// Cold caches can take up to a minute (free data plans allow 8 requests a minute).
const PROGRESS: [number, string][] = [
  [0, "Reading signal and market data…"],
  [4, "Loading price history and replaying similar setups…"],
  [15, "Still loading history. A first fetch can take up to a minute on the free data plan (8 requests a minute)…"],
];

function ProgressText() {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(id);
  }, []);
  const text = [...PROGRESS].reverse().find(([after]) => seconds >= after)?.[1];
  return (
    <p className="text-sm text-ink-muted">
      {text}
      {seconds >= 4 && <span className="num ml-2 text-ink-faint">{seconds}s</span>}
    </p>
  );
}

function FailureBox({ failure }: { failure: AnalyzeFailure }) {
  const soft = failure.kind === "rejected" || failure.kind === "not_connected";
  return (
    <div
      role="alert"
      className={`rounded-md border px-4 py-3 text-left ${
        soft ? "border-warn/40 bg-warn/10" : "border-down/40 bg-down-soft"
      }`}
    >
      <p
        className={`text-[11px] font-medium uppercase tracking-[0.12em] ${
          soft ? "text-warn" : "text-down"
        }`}
      >
        {FAILURE_TITLE[failure.kind]}
      </p>
      <p className="mt-1 text-[13px] text-ink">{failure.message}</p>
    </div>
  );
}

export function AnalyzeWorkspace() {
  const [text, setText] = useState("");
  const [state, setState] = useState<State>({ status: "idle" });
  const [timeframe, setTimeframe] = useState<ReplayTimeframe>("H1");
  const abortRef = useRef<AbortController | null>(null);

  const trimmed = text.trim();
  const tooLong = text.length > MAX_SIGNAL_LENGTH;
  const loading = state.status === "loading";
  const canSubmit = trimmed.length > 0 && !tooLong && !loading;

  async function analyze() {
    if (!canSubmit) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setState({ status: "loading" });
    try {
      const report = await analyzeSignal(text, controller.signal, { timeframe });
      setState({ status: "done", report });
    } catch (err) {
      if (controller.signal.aborted) return;
      const failure: AnalyzeFailure =
        err instanceof AnalyzeError
          ? err.failure
          : { kind: "server", message: "Unexpected error while analysing the signal." };
      setState({ status: "failed", failure });
    }
  }

  // What to show in the "What I understood" panel, if anything.
  const parsed =
    state.status === "done"
      ? state.report.parsed
      : state.status === "failed" && state.failure.kind === "not_connected"
        ? state.failure.parsed
        : null;

  return (
    <div className="flex flex-1 flex-col gap-4">
      <div className="grid gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <section
          aria-labelledby="signal-heading"
          className="flex flex-col rounded-lg border border-line bg-panel"
        >
          <div className="flex h-10 items-center justify-between border-b border-line px-4">
            <h2
              id="signal-heading"
              className="text-[11px] font-medium uppercase tracking-[0.14em] text-ink-muted"
            >
              Signal
            </h2>
            <span className={`num text-[11px] ${tooLong ? "text-down" : "text-ink-faint"}`}>
              {text.length}/{MAX_SIGNAL_LENGTH}
            </span>
          </div>

          <form
            className="flex flex-1 flex-col gap-3 p-4"
            onSubmit={(e) => {
              e.preventDefault();
              analyze();
            }}
          >
            <label htmlFor="signal" className="sr-only">
              Trading signal
            </label>
            <textarea
              id="signal"
              name="signal"
              rows={10}
              spellCheck={false}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                  e.preventDefault();
                  analyze();
                }
              }}
              placeholder="Paste a signal: direction, order type, size, instrument, entry, SL, TP"
              className="num min-h-56 flex-1 resize-y rounded-md border border-line bg-inset px-3 py-2.5 text-[13px] leading-relaxed text-ink placeholder:font-sans placeholder:text-ink-faint focus:border-line-strong focus:outline-none"
            />

            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="text-xs text-ink-faint">
                {tooLong
                  ? `Too long: maximum ${MAX_SIGNAL_LENGTH} characters.`
                  : "Reads the text and live market data. Nothing is stored. Ctrl+Enter to analyze."}
              </p>
              <div className="flex items-center gap-3">
              <fieldset className="flex items-center gap-1">
                <legend className="sr-only">Odds timeframe</legend>
                <span className="mr-1 text-[11px] text-ink-faint">Odds on</span>
                {REPLAY_TIMEFRAMES.map((tf) => (
                  <label
                    key={tf}
                    className={`num cursor-pointer rounded border px-2 py-0.5 text-[11px] ${
                      timeframe === tf ? "border-ink-faint bg-panel-raised text-ink" : "border-line text-ink-muted"
                    }`}
                  >
                    <input
                      type="radio"
                      name="odds-timeframe"
                      value={tf}
                      checked={timeframe === tf}
                      onChange={() => setTimeframe(tf)}
                      className="sr-only"
                    />
                    {tf}
                  </label>
                ))}
              </fieldset>
              <button
                type="submit"
                disabled={!canSubmit}
                className="h-8 rounded-md border border-line-strong bg-panel-raised px-4 text-[13px] font-medium text-ink transition-colors hover:border-ink-faint disabled:cursor-not-allowed disabled:opacity-40"
              >
                {loading ? "Analyzing…" : "Analyze"}
              </button>
              </div>
            </div>
          </form>
        </section>

        {parsed ? (
          <SignalResult result={parsed} />
        ) : (
          <PanelShell>
            <div
              aria-live="polite"
              className="flex flex-1 flex-col items-center justify-center px-6 py-16 text-center"
            >
              {state.status === "idle" && (
                <>
                  <p className="text-sm text-ink-muted">Nothing analysed yet.</p>
                  <p className="mt-1.5 max-w-xs text-xs text-ink-faint">
                    Paste a signal and press Analyze to see how it was read and checked.
                  </p>
                </>
              )}
              {state.status === "loading" && <ProgressText />}
              {state.status === "failed" && (
                <div className="max-w-sm">
                  <FailureBox failure={state.failure} />
                </div>
              )}
            </div>
          </PanelShell>
        )}
      </div>

      {state.status === "failed" && state.failure.kind === "not_connected" && (
        <FailureBox failure={state.failure} />
      )}
      {state.status === "done" && !state.report.analyzed && (
        <div role="status" className="rounded-md border border-line bg-panel px-4 py-3 text-[13px] text-ink">
          <span className="mr-2 text-[11px] font-medium uppercase tracking-[0.12em] text-ink-muted">
            Not analysed
          </span>
          {state.report.reason}
        </div>
      )}
      {state.status === "done" && state.report.analyzed && (
        <AnalysisReportView report={state.report} />
      )}
    </div>
  );
}
