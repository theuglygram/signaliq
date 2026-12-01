import { PageHeader } from "@/components/page-header";

export default function AnalyzePage() {
  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col">
      <PageHeader
        title="Analyze"
        subtitle="Paste a trading signal to estimate its chance of reaching take-profit before stop-loss."
      />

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
          </div>

          <div className="flex flex-1 flex-col gap-3 p-4">
            <label htmlFor="signal" className="sr-only">
              Trading signal
            </label>
            <textarea
              id="signal"
              name="signal"
              rows={10}
              spellCheck={false}
              placeholder="Paste a signal: direction, order type, size, instrument, entry, SL, TP"
              className="num min-h-56 flex-1 resize-y rounded-md border border-line bg-inset px-3 py-2.5 text-[13px] leading-relaxed text-ink placeholder:font-sans placeholder:text-ink-faint focus:border-line-strong focus:outline-none"
            />

            <div className="flex flex-wrap items-center justify-between gap-3">
              <p id="analyze-note" className="text-xs text-ink-faint">
                Signal parsing arrives in Step 2
              </p>
              <button
                type="button"
                disabled
                aria-describedby="analyze-note"
                className="h-8 rounded-md border border-line-strong bg-panel-raised px-4 text-[13px] font-medium text-ink disabled:cursor-not-allowed disabled:opacity-40"
              >
                Analyze
              </button>
            </div>
          </div>
        </section>

        <section
          aria-labelledby="report-heading"
          className="flex flex-col rounded-lg border border-line bg-panel"
        >
          <div className="flex h-10 items-center border-b border-line px-4">
            <h2
              id="report-heading"
              className="text-[11px] font-medium uppercase tracking-[0.14em] text-ink-muted"
            >
              Report
            </h2>
          </div>
          <div className="flex flex-1 flex-col items-center justify-center px-6 py-16 text-center">
            <p className="text-sm text-ink-muted">No report yet.</p>
            <p className="mt-1.5 max-w-xs text-xs text-ink-faint">
              Results will appear here once a signal has been analysed.
            </p>
          </div>
        </section>
      </div>
    </div>
  );
}
