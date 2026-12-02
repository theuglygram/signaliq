import type { InstrumentInfo, Issue, OrderType, ParsedSignal } from "@/lib/signals";

const ORDER_LABELS: Record<OrderType, string> = {
  MARKET: "MARKET",
  BUY_STOP: "BUY STOP",
  SELL_STOP: "SELL STOP",
  BUY_LIMIT: "BUY LIMIT",
  SELL_LIMIT: "SELL LIMIT",
};

const usd = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

function price(value: number, decimals: number): string {
  return value.toLocaleString("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

function plain(value: number): string {
  return value.toLocaleString("en-US", { maximumFractionDigits: 8 });
}

/** Panel frame shared by the result and the idle/loading/error states. */
export function PanelShell({
  children,
  badge,
}: {
  children: React.ReactNode;
  badge?: React.ReactNode;
}) {
  return (
    <section
      aria-labelledby="understood-heading"
      className="flex flex-col rounded-lg border border-line bg-panel"
    >
      <div className="flex h-10 items-center justify-between border-b border-line px-4">
        <h2
          id="understood-heading"
          className="text-[11px] font-medium uppercase tracking-[0.14em] text-ink-muted"
        >
          What I understood
        </h2>
        {badge}
      </div>
      <div className="flex flex-1 flex-col">{children}</div>
    </section>
  );
}

function Missing() {
  return <span className="text-ink-faint">not found</span>;
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[7.5rem_minmax(0,1fr)] items-baseline gap-3 border-b border-line/70 px-4 py-2 last:border-b-0">
      <dt className="text-xs text-ink-faint">{label}</dt>
      <dd className="min-w-0 text-[13px] text-ink">{children}</dd>
    </div>
  );
}

const ISSUE_STYLES = {
  error: {
    box: "border-down/40 bg-down-soft",
    title: "text-down",
    label: "Errors",
  },
  warning: {
    box: "border-warn/40 bg-warn/10",
    title: "text-warn",
    label: "Warnings",
  },
  note: {
    box: "border-line bg-panel-raised",
    title: "text-ink-muted",
    label: "Notes",
  },
} as const;

function IssueList({ kind, issues }: { kind: keyof typeof ISSUE_STYLES; issues: Issue[] }) {
  if (issues.length === 0) return null;
  const style = ISSUE_STYLES[kind];
  return (
    <div
      role={kind === "error" ? "alert" : undefined}
      aria-label={style.label}
      className={`rounded-md border px-3 py-2.5 ${style.box}`}
    >
      <p className={`text-[11px] font-medium uppercase tracking-[0.12em] ${style.title}`}>
        {style.label}
      </p>
      <ul className="mt-1.5 space-y-1">
        {issues.map((issue, i) => (
          <li key={`${issue.code}-${i}`} className="text-[13px] leading-snug text-ink">
            {issue.message}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ContractSizeNote({ instrument }: { instrument: InstrumentInfo }) {
  return (
    <p className="text-xs leading-relaxed text-ink-muted">
      <span className={instrument.contract_size_assumed ? "text-warn" : "text-ink"}>
        {instrument.contract_size_assumed
          ? "Assumed contract size: "
          : instrument.contract_size_source === "override"
            ? "Contract size (your override): "
            : "Contract size: "}
      </span>
      1 lot = <span className="num">{plain(instrument.contract_size)}</span>{" "}
      {instrument.contract_size === 1 ? "unit" : "units"} of {instrument.symbol}.
      {instrument.contract_size_assumed &&
        " Dollar values depend on this default; check it against your broker's contract specification."}
    </p>
  );
}

export function SignalResult({ result }: { result: ParsedSignal }) {
  const decimals = result.instrument?.price_decimals ?? 2;
  const directionClass =
    result.direction === "BUY" ? "text-up" : result.direction === "SELL" ? "text-down" : "";

  const marketPending = result.entry_source === "market_pending";

  const badge = result.complete ? (
    <span className="rounded border border-line-strong bg-panel-raised px-2 py-0.5 text-[11px] text-ink">
      Ready for analysis
    </span>
  ) : (
    <span
      className={`rounded border px-2 py-0.5 text-[11px] ${
        result.errors.length
          ? "border-down/40 bg-down-soft text-down"
          : "border-warn/40 bg-warn/10 text-warn"
      }`}
    >
      {result.errors.length ? "Can't use yet" : "Needs confirmation"}
    </span>
  );

  return (
    <PanelShell badge={badge}>
      <dl className="border-b border-line">
        <Row label="Order type">
          {result.order_type ? (
            <span className={`num font-medium ${directionClass}`}>
              {ORDER_LABELS[result.order_type]}
              {result.order_type === "MARKET" && result.direction && ` ${result.direction}`}
            </span>
          ) : result.direction ? (
            <span className={`num font-medium ${directionClass}`}>{result.direction}</span>
          ) : (
            <Missing />
          )}
        </Row>
        <Row label="Instrument">
          {result.instrument ? (
            <>
              <span className="num font-medium">{result.instrument.symbol}</span>
              <span className="ml-2 text-xs text-ink-faint">{result.instrument.display_name}</span>
            </>
          ) : (
            <Missing />
          )}
        </Row>
        <Row label="Lot size">
          {result.lot_size !== null ? <span className="num">{plain(result.lot_size)}</span> : <Missing />}
        </Row>
        <Row label="Entry">
          {result.entry !== null ? (
            <span className="num">
              {price(result.entry, decimals)}
              {marketPending && (
                <span className="ml-2 font-sans text-xs text-ink-faint">live price</span>
              )}
            </span>
          ) : marketPending ? (
            <span className="text-ink">Current market price (read when analysed)</span>
          ) : result.entry_range ? (
            <span className="num text-warn">
              {price(result.entry_range[0], decimals)} – {price(result.entry_range[1], decimals)}
              <span className="ml-2 font-sans text-xs">range, confirm one price</span>
            </span>
          ) : (
            <Missing />
          )}
        </Row>
        <Row label="Stop-loss">
          {result.stop_loss !== null ? (
            <span className="num">{price(result.stop_loss, decimals)}</span>
          ) : (
            <Missing />
          )}
        </Row>
        <Row label="Risk">
          {result.risk_points !== null ? (
            <span className="num">
              {price(result.risk_points, decimals)} pts
              <span className="mx-2 text-ink-faint">·</span>
              {result.risk_usd !== null ? (
                <span className="text-down">−{usd.format(result.risk_usd)}</span>
              ) : (
                <span className="font-sans text-xs text-ink-faint">$ needs lot size</span>
              )}
            </span>
          ) : marketPending && result.entry === null ? (
            <span className="text-ink-muted">calculated from live price</span>
          ) : (
            <span className="text-ink-faint">not calculated</span>
          )}
        </Row>
      </dl>

      <div className="border-b border-line px-4 py-3">
        <p className="mb-2 text-xs text-ink-faint">Take-profit</p>
        {result.take_profits.length === 0 ? (
          <p className="text-[13px] text-ink-muted">None given: you choose your exit</p>
        ) : (
          <table className="num w-full text-[13px]">
            <thead>
              <tr className="text-left text-[11px] text-ink-faint">
                <th scope="col" className="pb-1.5 font-normal">TP</th>
                <th scope="col" className="pb-1.5 text-right font-normal">Price</th>
                <th scope="col" className="pb-1.5 text-right font-normal">Reward pts</th>
                <th scope="col" className="pb-1.5 text-right font-normal">Reward $</th>
                <th scope="col" className="pb-1.5 text-right font-normal">R:R</th>
              </tr>
            </thead>
            <tbody>
              {result.take_profits.map((tp) => (
                <tr key={tp.index} className="border-t border-line/70">
                  <td className="py-1.5 text-ink-muted">TP{tp.index}</td>
                  <td className="py-1.5 text-right">{price(tp.price, decimals)}</td>
                  <td className="py-1.5 text-right">
                    {tp.reward_points !== null ? price(tp.reward_points, decimals) : "—"}
                  </td>
                  <td className="py-1.5 text-right text-up">
                    {tp.reward_usd !== null ? `+${usd.format(tp.reward_usd)}` : "—"}
                  </td>
                  <td className="py-1.5 text-right">
                    {tp.risk_reward !== null ? `1:${tp.risk_reward.toFixed(2)}` : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="flex flex-col gap-3 p-4">
        <IssueList kind="error" issues={result.errors} />
        <IssueList kind="warning" issues={result.warnings} />
        <IssueList kind="note" issues={result.notes} />
        {result.instrument && <ContractSizeNote instrument={result.instrument} />}
        <p className="text-xs text-ink-faint">
          This panel is what was read from your text. Market checks and historical hit rates of
          similar setups appear below.
        </p>
      </div>
    </PanelShell>
  );
}
