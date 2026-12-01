"use client";

import { useEffect, useState } from "react";

import { HEALTH_URL } from "@/lib/config";

export type BackendStatus = "checking" | "connected" | "offline";

type Props = {
  healthUrl?: string;
  intervalMs?: number;
  timeoutMs?: number;
};

const LABELS: Record<BackendStatus, string> = {
  checking: "Checking",
  connected: "Connected",
  offline: "Offline",
};

const DOT: Record<BackendStatus, string> = {
  checking: "bg-ink-faint animate-pulse",
  connected: "bg-up shadow-[0_0_6px_var(--siq-up)]",
  offline: "bg-down",
};

async function checkHealth(url: string, timeoutMs: number): Promise<BackendStatus> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(url, { cache: "no-store", signal: controller.signal });
    if (!res.ok) return "offline";
    const body: unknown = await res.json();
    const ok =
      typeof body === "object" && body !== null && (body as { status?: unknown }).status === "ok";
    return ok ? "connected" : "offline";
  } catch {
    return "offline";
  } finally {
    clearTimeout(timer);
  }
}

export function StatusIndicator({
  healthUrl = HEALTH_URL,
  intervalMs = 15_000,
  timeoutMs = 5_000,
}: Props) {
  const [status, setStatus] = useState<BackendStatus>("checking");

  useEffect(() => {
    let active = true;
    const run = async () => {
      const next = await checkHealth(healthUrl, timeoutMs);
      if (active) setStatus(next);
    };
    run();
    const id = setInterval(run, intervalMs);
    return () => {
      active = false;
      clearInterval(id);
    };
  }, [healthUrl, intervalMs, timeoutMs]);

  return (
    <div
      role="status"
      aria-live="polite"
      title={`API health: ${healthUrl}`}
      className="flex items-center gap-2 rounded-md border border-line bg-panel px-2.5 py-1 text-xs"
    >
      <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${DOT[status]}`} />
      <span className="text-ink-faint">API</span>
      <span
        data-status={status}
        className={
          status === "connected"
            ? "text-ink"
            : status === "offline"
              ? "text-down"
              : "text-ink-muted"
        }
      >
        {LABELS[status]}
      </span>
    </div>
  );
}
