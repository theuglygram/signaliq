import type {
  ActionLabel,
  Alternative,
  ExitLevel,
  HitStats,
  OddsReport,
  SuggestionsReport,
  VerdictLabel,
} from "@/lib/analysis";
import { formatUtc } from "@/lib/markets";

// Wording rule: every figure is a historical hit rate of similar setups, never a
// prediction, and is always shown with its sample size and 95% range.

const pct = (x: number | null | undefined, digits = 0) =>
  x === null || x === undefined ? "—" : `${(x * 100).toFixed(digits)}%`;
const rr = (x: number | null | undefined) => (x === null || x === undefined ? "—" : `${x >= 0 ? "+" : ""}${x.toFixed(2)}R`);
const usd = (x: number | null | undefined) =>
  x === null || x === undefined
    ? "—"
    : `${x < 0 ? "−" : x > 0 ? "+" : ""}$${Math.abs(x).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const price = (x: number, decimals: number) =>
  x.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });

const VERDICT: Record<VerdictLabel, { text: string; cls: string }> = {
  above_break_even: { text: "Above break-even", cls: "border-up/40 bg-up-soft text-up" },
  near_break_even: { text: "Not distinguishable from break-even", cls: "border-warn/40 bg-warn/10 text-warn" },
  below_break_even: { text: "Below break-even", cls: "border-down/40 bg-down-soft text-down" },
  not_available: { text: "Not enough history", cls: "border-line-strong bg-panel-raised text-ink-muted" },
};

const ACTION: Record<ActionLabel, string> = {
  take_as_given: "border-up/40 bg-up-soft text-up",
  take_with_changes: "border-warn/40 bg-warn/10 text-warn",
  wait_for_better_entry: "border-warn/40 bg-warn/10 text-warn",
  no_measurable_edge: "border-line-strong bg-panel-raised text-ink",
  skip: "border-down/40 bg-down-soft text-down",
};

function Panel({ id, title, right, children }: { id: string; title: string; right?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section aria-labelledby={id} className="rounded-lg border border-line bg-panel">
      <div className="flex min-h-10 flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2">
        <h2 id={id} className="text-[11px] font-medium uppercase tracking-[0.14em] text-ink-muted">
          {title}
        </h2>
        {right}
      </div>
      {children}
    </section>
  );
}

/** The always-visible note: never a prediction, spread included or not. */
export function OddsNote({ odds }: { odds: OddsReport }) {
  return (
    <p role="note" className="rounded-md border border-warn/40 bg-warn/10 px-3 py-2 text-[13px] font-medium text-warn">
      {odds.disclaimer} {odds.spread_note}
    </p>
  );
}

/** 0-100% track: the 95% range as a band, the hit rate as a tick, break-even as a line. */
function RangeBar({ stats }: { stats: HitStats }) {
  const lo = stats.hit_ci.low * 100;
  const hi = stats.hit_ci.high * 100;
  return (
    <div className="relative mt-2 h-2 rounded bg-inset" aria-hidden>
      <div className="absolute inset-y-0 rounded bg-ink-faint/40" style={{ left: `${lo}%`, width: `${Math.max(0.5, hi - lo)}%` }} />
      {stats.hit_rate !== null && (
        <div className="absolute -inset-y-0.5 w-0.5 bg-ink" style={{ left: `${stats.hit_rate * 100}%` }} />
      )}
      <div className="absolute -inset-y-1 w-px bg-warn" style={{ left: `${stats.break_even * 100}%` }} />
    </div>
  );
}

/** EV per trade = target% x reward - stop% x 1R + open-at-horizon% x their average R. */
export function EvBreakdown({ stats, compact = false }: { stats: HitStats; compact?: boolean }) {
  if (stats.hit_rate === null || stats.ev_r === null) return null;
  const t = stats.timeout_rate ?? 0;
  const parts = (
    <>
      target {pct(stats.hit_rate)} × {stats.reward_risk.toFixed(2)}R − stop {pct(stats.loss_rate)} × 1R + open at
      horizon {pct(t)} × {t > 0 ? rr(stats.timeout_mean_r) : "0R"} = {rr(stats.ev_r)}
    </>
  );
  if (compact) {
    return (
      <span className="num block text-[11px] text-ink-faint" data-testid="ev-breakdown">
        {parts}
      </span>
    );
  }
  return (
    <div className="mt-1 text-xs text-ink-muted" data-testid="ev-breakdown">
      <p className="num">EV per trade: {parts}</p>
      <p className="mt-0.5 text-[11px] text-ink-faint">
        Break-even {pct(stats.break_even)} assumes every trade that misses the target loses 1R. Trades still open at
        the horizon are closed at their actual result, so EV can be positive below break-even (or negative above it).
      </p>
    </div>
  );
}

function StatsBlock({ stats, title }: { stats: HitStats; title: string }) {
  return (
    <div>
      <p className="text-xs text-ink-faint">{title}</p>
      {stats.too_few || stats.hit_rate === null ? (
        <p className="mt-1 text-[13px] text-ink-muted">Too few similar cases ({stats.n}).</p>
      ) : (
        <>
          <p className="num mt-1 text-2xl font-medium text-ink">
            {pct(stats.hit_rate)}
            <span className="ml-2 font-sans text-xs font-normal text-ink-muted">
              95% range {pct(stats.hit_ci.low)}–{pct(stats.hit_ci.high)} · break-even {pct(stats.break_even)}
            </span>
          </p>
          <RangeBar stats={stats} />
          <p className="num mt-2 text-xs text-ink-muted">
            n {stats.n.toLocaleString("en-US")} · n_eff {Math.round(stats.n_eff).toLocaleString("en-US")} · stop first{" "}
            {pct(stats.loss_rate)} · still open at the horizon {pct(stats.timeout_rate)} · average {rr(stats.ev_r)}
            {stats.ev_usd !== null && ` (${usd(stats.ev_usd)} at your lot)`}
          </p>
          <EvBreakdown stats={stats} />
        </>
      )}
    </div>
  );
}

function ExitTable({ levels, decimals }: { levels: ExitLevel[]; decimals: number }) {
  return (
    <div className="overflow-x-auto">
      <table className="num w-full min-w-[76rem] text-[13px]" aria-label="Exit levels">
        <thead>
          <tr className="text-left text-[11px] text-ink-faint">
            <th scope="col" className="px-4 py-2 font-normal">Exit</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Price</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Distance</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">R:R</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Profit $</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Hit rate (95% range)</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Break-even</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">EV R</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Stop / open (avg R)</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">EV $</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Median bars</th>
            <th scope="col" className="py-2 pl-3 pr-4 font-normal">Note</th>
          </tr>
        </thead>
        <tbody>
          {levels.map((lv) => (
            <tr key={`${lv.label}-${lv.price}`} data-best={lv.best_ev || undefined} className="border-t border-line/70">
              <td className="px-4 py-1.5 font-sans text-ink">{lv.label}</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right">{price(lv.price, decimals)}</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right text-ink-muted">{lv.distance_atr.toFixed(2)} ATR</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right">{lv.reward_risk.toFixed(2)}</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right text-up">{usd(lv.profit_usd)}</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right">
                {lv.stats.too_few ? "too few" : `${pct(lv.stats.hit_rate)} (${pct(lv.stats.hit_ci.low)}–${pct(lv.stats.hit_ci.high)})`}
              </td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right text-ink-muted">{pct(lv.stats.break_even)}</td>
              <td className={`whitespace-nowrap px-2 py-1.5 text-right ${(lv.stats.ev_r ?? 0) >= 0 ? "text-up" : "text-down"}`}>{rr(lv.stats.ev_r)}</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right text-[11px] text-ink-muted">
                {lv.stats.too_few
                  ? "—"
                  : `${pct(lv.stats.loss_rate)} / ${pct(lv.stats.timeout_rate)}${(lv.stats.timeout_rate ?? 0) > 0 ? ` (${rr(lv.stats.timeout_mean_r)})` : ""}`}
              </td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right">{usd(lv.stats.ev_usd)}</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right text-ink-muted">{lv.stats.median_bars_to_hit ?? "—"}</td>
              <td className="py-1.5 pl-3 pr-4 font-sans text-[11px]">
                {lv.best_ev && <span className="mr-1 rounded border border-up/40 bg-up-soft px-1.5 py-0.5 text-up">Best EV</span>}
                {lv.not_distinguishable && <span className="text-warn">not distinguishable from break-even</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function OddsSection({ odds, decimals }: { odds: OddsReport; decimals: number }) {
  if (!odds.available || !odds.params || !odds.baseline) {
    return (
      <Panel id="odds" title="Odds (historical)">
        <div className="space-y-3 p-4">
          <OddsNote odds={odds} />
          <div role="alert" className="rounded-md border border-warn/40 bg-warn/10 px-3 py-2.5">
            <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-warn">Odds not available</p>
            <p className="mt-1 text-[13px] text-ink">{odds.reason}</p>
          </div>
        </div>
      </Panel>
    );
  }
  const p = odds.params;
  const verdict = odds.verdict;
  const cond = odds.conditional;
  return (
    <Panel
      id="odds"
      title="Odds (historical)"
      right={
        <span className="num text-[11px] text-ink-faint">
          {p.timeframe} · {p.candles.count.toLocaleString("en-US")} candles · horizon {p.horizon_bars} bars
        </span>
      }
    >
      <div className="space-y-4 p-4">
        <OddsNote odds={odds} />
        {odds.policy_note && (
          <p className="text-xs text-ink-muted" data-testid="policy-note">
            {odds.policy_note}
          </p>
        )}
        <div className="grid gap-5 md:grid-cols-2">
          <StatsBlock
            stats={odds.baseline}
            title={`Target before stop, similar setups at ${odds.reference_target?.label ?? "the target"} (${odds.baseline.reward_risk.toFixed(2)}R)`}
          />
          <div className="space-y-3">
            {odds.pending && (
              <p className="text-[13px] text-ink">
                Order filled in <span className="num">{pct(odds.pending.p_triggered)}</span> of similar situations within{" "}
                {odds.pending.trigger_window_bars} bars (range {pct(odds.pending.p_triggered_ci.low)}–
                {pct(odds.pending.p_triggered_ci.high)}). Per signal, counting unfilled orders as 0R:{" "}
                <span className="num">{pct(odds.pending.combined_hit_rate)}</span> reached the target, average{" "}
                <span className="num">{rr(odds.pending.combined_ev_r)}</span>.
              </p>
            )}
            {cond && (
              <div className="text-[13px] text-ink">
                <p className="text-xs text-ink-faint">
                  Same trend state on {cond.trend_timeframe} ({cond.trend_state})
                </p>
                {cond.available && cond.stats ? (
                  <p className="num mt-1">
                    {pct(cond.stats.hit_rate)} (range {pct(cond.stats.hit_ci.low)}–{pct(cond.stats.hit_ci.high)}), n{" "}
                    {cond.stats.n.toLocaleString("en-US")}, n_eff {Math.round(cond.stats.n_eff)}
                  </p>
                ) : null}
                {cond.available && cond.stats ? (
                  <EvBreakdown stats={cond.stats} compact />
                ) : null}
                {cond.reason && <p className="mt-1 text-xs text-ink-muted">{cond.reason}</p>}
              </div>
            )}
            <p className="text-xs text-ink-muted" data-testid="validation-line">
              {odds.validation?.available ? odds.validation.summary : "Estimate check: not validated."}
              {odds.validation?.trend_note && ` ${odds.validation.trend_note}`}
            </p>
          </div>
        </div>

        {verdict && (
          <div data-verdict={verdict.label}>
            <span className={`rounded border px-2 py-0.5 text-[11px] font-medium ${VERDICT[verdict.label].cls}`}>
              {VERDICT[verdict.label].text}
            </span>
            <span className="ml-2 text-xs text-ink-faint">judged at {verdict.reference}, {verdict.basis}</span>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-[13px] text-ink">
              {verdict.reasons.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
      <div className="border-t border-line">
        <p className="px-4 pt-3 text-xs text-ink-faint">
          Exit levels: you choose where to exit. Each row is replayed separately with the same stop.
        </p>
        <ExitTable levels={odds.exit_levels} decimals={decimals} />
      </div>
    </Panel>
  );
}

function AlternativesTable({ alts, decimals }: { alts: Alternative[]; decimals: number }) {
  return (
    <div className="overflow-x-auto">
      <table className="num w-full min-w-[76rem] text-[13px]" aria-label="Alternatives">
        <thead>
          <tr className="text-left text-[11px] text-ink-faint">
            <th scope="col" className="px-4 py-2 font-normal">Alternative</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Entry</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">SL</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Hit rate (95% range)</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Filled</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">EV R / signal</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Δ EV</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Risk $ at your lot</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Lot for equal risk</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">EV $ (equal risk)</th>
            <th scope="col" className="px-2 py-2 text-right font-normal">Held out-of-sample</th>
            <th scope="col" className="py-2 pl-3 pr-4 font-normal">Result</th>
          </tr>
        </thead>
        <tbody>
          {alts.map((a) => (
            <tr key={a.label} data-meaningful={a.meaningful || undefined} className="border-t border-line/70">
              <td className="px-4 py-1.5 font-sans">
                <span className="text-ink">{a.label}</span>
                <span className="block text-[11px] text-ink-faint">{a.description}</span>
              </td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right">{price(a.entry, decimals)}</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right">
                {price(a.stop_loss, decimals)}
                <span className="block text-[11px] text-ink-faint">{a.sl_distance_atr.toFixed(2)} ATR</span>
              </td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right">
                {a.stats.too_few ? "too few" : `${pct(a.stats.hit_rate)} (${pct(a.stats.hit_ci.low)}–${pct(a.stats.hit_ci.high)})`}
                {!a.stats.too_few && <EvBreakdown stats={a.stats} compact />}
              </td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right">{a.p_triggered === null ? "—" : pct(a.p_triggered)}</td>
              <td className={`whitespace-nowrap px-2 py-1.5 text-right ${(a.ev_r ?? 0) >= 0 ? "text-up" : "text-down"}`}>{rr(a.ev_r)}</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right">{a.kind === "original" ? "—" : rr(a.delta_ev_r)}</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right">{a.risk_usd_at_signal_lot === null ? "—" : `$${a.risk_usd_at_signal_lot.toFixed(2)}`}</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right">{a.recommended_lot ?? "—"}</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right">{usd(a.ev_usd_equal_risk)}</td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right font-sans">{a.held_out === null ? "—" : a.held_out ? "yes" : "no"}</td>
              <td className={`py-1.5 pl-3 pr-4 font-sans text-[11px] ${a.meaningful ? "text-up" : "text-ink-muted"}`}>
                {a.kind === "original" ? "as given" : a.meaningful ? "Meaningful improvement" : "No clear difference"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// "Take as given" is only ever used above break-even, so its banner can be green.
function bannerClass(s: SuggestionsReport): string {
  return s.action ? ACTION[s.action] : "";
}

export function SuggestionsSection({ suggestions, decimals }: { suggestions: SuggestionsReport; decimals: number }) {
  if (!suggestions.available || !suggestions.action) {
    return (
      <Panel id="suggestions" title="Suggestions">
        <p className="p-4 text-[13px] text-ink-muted">Suggestions not available: {suggestions.reason}</p>
      </Panel>
    );
  }
  return (
    <Panel
      id="suggestions"
      title="Suggestions"
      right={
        suggestions.holdout_split_at && (
          <span className="text-[11px] text-ink-faint">hold-out from {formatUtc(suggestions.holdout_split_at)}</span>
        )
      }
    >
      <div className="p-4">
        <div role="status" data-action={suggestions.action} className={`rounded-md border px-4 py-3 ${bannerClass(suggestions)}`}>
          <p className="text-[11px] font-medium uppercase tracking-[0.12em]">Recommended action</p>
          <p className="mt-0.5 text-base font-medium">
            {suggestions.action_label}
            {suggestions.level !== null && <span className="num ml-2">at {price(suggestions.level, decimals)}</span>}
          </p>
          {suggestions.changes.length > 0 && (
            <ul className="mt-1.5 list-disc pl-5 text-[13px] text-ink">
              {suggestions.changes.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          )}
          <ul className="mt-1.5 space-y-1 text-[13px] text-ink">
            {suggestions.reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
          <p className="mt-2 text-xs font-medium">{suggestions.disclaimer}</p>
        </div>
      </div>
      <div className="border-t border-line">
        <p className="px-4 pt-3 text-xs text-ink-faint">
          Same replay for every row. EV is per signal (an entry that never fills counts as 0R). A change counts only if
          its range does not overlap the original&apos;s and it also did better on the later, held-out part of history.
        </p>
        <AlternativesTable alts={suggestions.alternatives} decimals={decimals} />
      </div>
    </Panel>
  );
}
