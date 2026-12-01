import type { Metadata } from "next";

import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";

export const metadata: Metadata = { title: "Markets · SignalIQ" };

export default function MarketsPage() {
  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col">
      <PageHeader title="Markets" subtitle="Market data for supported instruments." />
      <EmptyState title="No market data connected" />
    </div>
  );
}
