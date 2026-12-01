import { StatusIndicator } from "@/components/status-indicator";

export function TopBar() {
  return (
    <header className="flex h-12 shrink-0 items-center justify-between gap-4 border-b border-line bg-canvas/80 px-4 md:px-6">
      <div className="flex items-center gap-3 text-xs text-ink-faint">
        <span className="uppercase tracking-[0.14em]">Signal analysis</span>
        <span aria-hidden className="hidden h-3 w-px bg-line-strong sm:block" />
        <span className="hidden sm:inline">BTC · ETH · EURUSD · XAU · XAG</span>
      </div>
      <StatusIndicator />
    </header>
  );
}
