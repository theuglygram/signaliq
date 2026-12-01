import type { Metadata } from "next";

import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";

export const metadata: Metadata = { title: "Settings · SignalIQ" };

export default function SettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col">
      <PageHeader title="Settings" />
      <EmptyState title="No settings yet" />
    </div>
  );
}
