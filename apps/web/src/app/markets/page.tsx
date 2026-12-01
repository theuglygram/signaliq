import type { Metadata } from "next";

import { MarketsView } from "@/components/markets-view";
import { PageHeader } from "@/components/page-header";

export const metadata: Metadata = { title: "Markets · SignalIQ" };

export default function MarketsPage() {
  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col">
      <PageHeader
        title="Markets"
        subtitle="Live prices and locally cached closed candles. Charts come later."
      />
      <MarketsView />
    </div>
  );
}
