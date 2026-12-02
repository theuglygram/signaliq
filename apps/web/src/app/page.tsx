import { AnalyzeWorkspace } from "@/components/analyze-workspace";
import { PageHeader } from "@/components/page-header";

export default function AnalyzePage() {
  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col">
      <PageHeader
        title="Analyze"
        subtitle="Paste a trading signal, confirm how it was read, and see factual checks against live market data."
      />
      <AnalyzeWorkspace />
    </div>
  );
}
