import type { AnalysisReport, Check, CheckStatus, Level, TimeframeAnalysis } from "@/lib/analysis";
import { formatUtc } from "@/lib/markets";

import { OddsSection, SuggestionsSection } from "./odds-report";

const STATUS_STYLE: Record<CheckStatus, { label: string; badge: string; bar: string }> = {
  good: { label: "Good", badge: "border-up/40 bg-up-soft text-up", bar: "bg-up" },
  caution: { label: "Caution", badge: "border-warn/40 bg-warn/10 text-warn", bar: "bg-warn" },
  bad: { label: "Bad", badge: "border-down/40 bg-down-soft text-down", bar: "bg-down" },
  info: { label: "Info", badge: "border-line-strong bg-panel-raised text-ink-muted", bar: "bg-line-strong" },
};

const TREND_STYLE: Record<TimeframeAnalysis["trend"], string> = {
  up: "text-up",
  down: "text-down",
  sideways: "text-ink-muted",
  insufficient_data: "text-ink-faint",
};

function fmtNum(v: number, decimals = 2): string {
  return v.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

function Panel({ title, children, right }: { title: string; children: React.ReactNode; right?: React.ReactNode }) {
  const id = `panel-${title.toLowerCase().replace(/[^a-z]+/g, "-")}`;
  return (
    <section aria-labelledby={id} className="rounded-lg border border-line bg-panel">
      <div className="flex h-10 items-center justify-between gap-3 border-b border-line px-4">
        <h2 id={id} className="text-[11px] font-medium uppercase tracking-[0.14em] text-ink-muted">
          {title}
        </h2>
        {right}
      </div>
      {children}
    </section>
  );
}

/** Only scalar numbers/strings are shown as chips; nested data stays in the API response. */
function DataChips({ data }: { data: Record<string, unknown> }) {
  const entries = Object.entries(data).filter(
    (entry): entry is [string, number | string] =>
      (typeof entry[1] === "number" && Number.isFinite(entry[1])) || typeof entry[1] === "string",
  );
  if (!entries.length) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1.5">
      {entries.map(([k, v]) => (
        <span key={k} className="num rounded border border-line bg-inset px-1.5 py-0.5 text-[11px] text-ink-muted">
          <span className="text-ink-faint">{k}</span>{" "}
          {typeof v === "number" ? v.toLocaleString("en-US", { maximumFractionDigits: 4 }) : v}
        </span>
      ))}
    </div>
  );
}

function CheckRow({ check }: { check: Check }) {
  const style = STATUS_STYLE[check.status];
  return (
    <li data-status={check.status} className="relative border-b border-line/70 py-3 pl-5 pr-4 last:border-b-0">
      <span aria-hidden className={`absolute inset-y-3 left-0 w-0.5 rounded-r ${style.bar}`} />
      <div className="flex flex-wrap items-center gap-2">
        <span className={`rounded border px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wider ${style.badge}`}>
          {style.label}
        </span>
        <span className="text-[13px] font-medium text-ink">{check.title}</span>
      </div>
      <p className="mt-1.5 text-[13px] leading-relaxed text-ink">{check.message}</p>
      <DataChips data={check.data} />
    </li>
  );
}

function LevelList({ title, levels, decimals }: { title: string; levels: Level[]; decimals: number }) {
  return (
    <div>
      <p className="mb-1.5 text-xs text-ink-faint">{title}</p>
      {levels.length === 0 ? (
        <p className="text-[13px] text-ink-faint">None found</p>
      ) : (
        <table className="num w-full text-[13px]">
          <tbody>
            {levels.map((lv) => (
              <tr key={lv.price} className="border-t border-line/70">
                <td className="py-1.5">{fmtNum(lv.price, decimals)}</td>
                <td className="py-1.5 text-right text-ink-muted">
                  {lv.touches} touch{lv.touches === 1 ? "" : "es"}
                </td>
                <td className="py-1.5 text-right text-ink-muted">
                  {lv.distance_atr !== null ? `${lv.distance_atr.toFixed(2)} ATR` : "—"}
                </td>
                <td className="py-1.5 pl-3 text-right font-sans text-[11px] text-ink-faint">
                  {lv.timeframes.join("+")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export function AnalysisReportView({ report }: { report: AnalysisReport }) {
  const decimals = report.parsed.instrument?.price_decimals ?? 2;
  const counts = report.checks.reduce<Record<CheckStatus, number>>(
    (acc, c) => ({ ...acc, [c.status]: acc[c.status] + 1 }),
    { good: 0, caution: 0, bad: 0, info: 0 },
  );

  return (
    <div className="flex flex-col gap-4">
      <p
        role="note"
        className="rounded-md border border-warn/40 bg-warn/10 px-4 py-2.5 text-[13px] font-medium text-warn"
      >
        {report.disclaimer}
      </p>

      {report.price && (
        <Panel title="Live price" right={<span className="text-[11px] text-ink-muted">{report.price.source.label}</span>}>
          <div className="flex flex-wrap items-end gap-x-6 gap-y-2 px-4 py-3">
            <p className="num text-2xl font-medium text-ink">
              {fmtNum(report.price.value, decimals)}
              <span className="ml-2 font-sans text-xs font-normal text-ink-faint">
                {report.price.source.quote_currency}
              </span>
            </p>
            <p className="text-xs text-ink-muted">
              {report.price.provider_symbol} · fetched{" "}
              <span className="num">{formatUtc(report.price.fetched_at, true)}</span>
            </p>
          </div>
          <p className="px-4 pb-3 text-xs leading-relaxed text-warn">{report.price.source.caveat}</p>
        </Panel>
      )}

      <Panel title="Trend by timeframe">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[40rem] text-[13px]">
            <thead>
              <tr className="text-left text-[11px] text-ink-faint">
                <th scope="col" className="px-4 py-2 font-normal">TF</th>
                <th scope="col" className="py-2 font-normal">Trend</th>
                <th scope="col" className="py-2 text-right font-normal">RSI</th>
                <th scope="col" className="py-2 text-right font-normal">ATR</th>
                <th scope="col" className="py-2 pl-6 pr-4 font-normal">Why</th>
              </tr>
            </thead>
            <tbody>
              {report.timeframes.map((t) => (
                <tr key={t.timeframe} className="border-t border-line/70 align-top">
                  <td className="num px-4 py-2 text-ink-muted">{t.timeframe}</td>
                  <td className={`num py-2 font-medium ${TREND_STYLE[t.trend]}`}>
                    {t.trend === "insufficient_data" ? "not enough data" : t.trend}
                  </td>
                  <td className="num py-2 text-right">{t.indicators.rsi !== null ? t.indicators.rsi.toFixed(1) : "—"}</td>
                  <td className="num py-2 text-right">
                    {t.indicators.atr !== null ? fmtNum(t.indicators.atr, decimals) : "—"}
                  </td>
                  <td className="py-2 pl-6 pr-4 text-xs leading-relaxed text-ink-muted">
                    <ul>
                      {t.reasons.map((r) => (
                        <li key={r}>{r}</li>
                      ))}
                    </ul>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      {report.levels && (
        <Panel
          title="Key levels"
          right={
            <span className="num text-[11px] text-ink-faint">
              {report.levels.reference_timeframe} ATR{" "}
              {report.levels.reference_atr !== null ? fmtNum(report.levels.reference_atr, decimals) : "—"}
            </span>
          }
        >
          <div className="grid gap-4 px-4 py-3 md:grid-cols-2">
            <LevelList title="Resistance above price" levels={report.levels.above} decimals={decimals} />
            <LevelList title="Support below price" levels={report.levels.below} decimals={decimals} />
          </div>
        </Panel>
      )}

      <Panel
        title="Setup checks"
        right={
          <span className="num text-[11px] text-ink-faint">
            {counts.good} good · {counts.caution} caution · {counts.bad} bad · {counts.info} info
          </span>
        }
      >
        <ul>
          {report.checks.map((c) => (
            <CheckRow key={c.id} check={c} />
          ))}
        </ul>
      </Panel>

      {report.odds && <OddsSection odds={report.odds} decimals={decimals} />}
      {report.suggestions && <SuggestionsSection suggestions={report.suggestions} decimals={decimals} />}

      {report.reproducibility && (
        <details className="rounded-lg border border-line bg-panel px-4 py-3 text-xs text-ink-muted">
          <summary className="cursor-pointer text-[11px] uppercase tracking-[0.14em]">Reproducibility</summary>
          <p className="mt-2">
            Analysed <span className="num">{formatUtc(report.reproducibility.analyzed_at, true)}</span> with{" "}
            {report.reproducibility.provider} data (closed candles only).
          </p>
          <table className="num mt-2 w-full max-w-xl">
            <tbody>
              {Object.entries(report.reproducibility.candles).map(([tf, r]) => (
                <tr key={tf}>
                  <td className="py-0.5 pr-3">{tf}</td>
                  <td className="py-0.5 pr-3 text-right">{r.count.toLocaleString("en-US")}</td>
                  <td className="py-0.5">
                    {formatUtc(r.first_open_at)} → {formatUtc(r.last_open_at)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <pre className="num mt-2 max-h-60 overflow-auto rounded bg-inset p-2 text-[11px]">
            {JSON.stringify(report.reproducibility.config, null, 2)}
          </pre>
        </details>
      )}
    </div>
  );
}
