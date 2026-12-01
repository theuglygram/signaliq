import type { Metadata } from "next";

import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";

export const metadata: Metadata = { title: "History · SignalIQ" };

export default function HistoryPage() {
  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col">
      <PageHeader title="History" subtitle="Past signal analyses." />
      <EmptyState title="No history yet" />
    </div>
  );
}
