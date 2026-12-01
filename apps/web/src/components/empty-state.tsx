type Props = {
  title: string;
  description?: string;
};

export function EmptyState({ title, description = "Coming in a later step." }: Props) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-line px-6 py-16 text-center">
      <p className="text-sm font-medium text-ink">{title}</p>
      <p className="mt-1.5 max-w-sm text-sm text-ink-muted">{description}</p>
    </div>
  );
}
