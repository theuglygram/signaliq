"use client";

import { useRef, useState } from "react";

import { PanelShell, SignalResult } from "@/components/signal-result";
import {
  MAX_SIGNAL_LENGTH,
  ParseError,
  type ParseFailure,
  type ParsedSignal,
  parseSignal,
} from "@/lib/signals";

type State =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "done"; result: ParsedSignal }
  | { status: "failed"; failure: ParseFailure };

export function AnalyzeWorkspace() {
  const [text, setText] = useState("");
  const [state, setState] = useState<State>({ status: "idle" });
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
      const result = await parseSignal(text, controller.signal);
      setState({ status: "done", result });
    } catch (err) {
      if (controller.signal.aborted) return;
      const failure: ParseFailure =
        err instanceof ParseError
          ? err.failure
          : { kind: "server", message: "Unexpected error while parsing the signal." };
      setState({ status: "failed", failure });
    }
  }

  return (
    <div className="grid flex-1 gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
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
                : "Reads the text only. Nothing is stored. Ctrl+Enter to analyze."}
            </p>
            <button
              type="submit"
              disabled={!canSubmit}
              className="h-8 rounded-md border border-line-strong bg-panel-raised px-4 text-[13px] font-medium text-ink transition-colors hover:border-ink-faint disabled:cursor-not-allowed disabled:opacity-40"
            >
              {loading ? "Analyzing…" : "Analyze"}
            </button>
          </div>
        </form>
      </section>

      {state.status === "done" ? (
        <SignalResult result={state.result} />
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
                  Paste a signal and press Analyze to see how it was read.
                </p>
              </>
            )}
            {state.status === "loading" && <p className="text-sm text-ink-muted">Reading signal…</p>}
            {state.status === "failed" && (
              <div
                role="alert"
                className={`max-w-sm rounded-md border px-4 py-3 text-left ${
                  state.failure.kind === "rejected"
                    ? "border-warn/40 bg-warn/10"
                    : "border-down/40 bg-down-soft"
                }`}
              >
                <p
                  className={`text-[11px] font-medium uppercase tracking-[0.12em] ${
                    state.failure.kind === "rejected" ? "text-warn" : "text-down"
                  }`}
                >
                  {state.failure.kind === "offline"
                    ? "API offline"
                    : state.failure.kind === "rejected"
                      ? "Not accepted"
                      : "Server error"}
                </p>
                <p className="mt-1 text-[13px] text-ink">{state.failure.message}</p>
              </div>
            )}
          </div>
        </PanelShell>
      )}
    </div>
  );
}
