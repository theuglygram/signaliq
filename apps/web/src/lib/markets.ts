import { API_URL } from "@/lib/config";

export const TIMEFRAMES = ["M5", "M15", "H1", "H4", "D1"] as const;
export type Timeframe = (typeof TIMEFRAMES)[number];

export type Source = {
  provider: string;
  market: string;
  quote_currency: string;
  label: string;
  caveat: string;
};

export type MarketSession = {
  open: boolean;
  calendar: string;
  closed_since: string | null;
  reopens_at: string | null;
  next_close: string | null;
  note: string | null;
};

export type MarketStatus = "connected" | "not_configured" | "not_connected";

export type MarketInfo = {
  symbol: string;
  display_name: string;
  status: MarketStatus;
  message: string | null;
  provider: string | null;
  provider_symbol: string | null;
  source: Source | null;
  timeframes: Timeframe[];
  market: MarketSession | null;
  last_candle_timeframe: Timeframe;
  last_candle_at: string | null;
  price_ttl_seconds: number | null;
  price_decimals: number;
  contract_size: number;
  contract_size_source: "default" | "override";
};

export type ProviderUsage = {
  day: string;
  used_today: number;
  daily_limit: number;
  per_minute_limit: number;
  used_last_minute: number;
  exhausted: boolean;
  resets_at: string;
  note: string;
};

export type ProviderStatus = {
  name: string;
  configured: boolean;
  message: string | null;
  base_url: string | null;
  last_success_at: string | null;
  last_error_code: string | null;
  last_error_message: string | null;
  last_error_at: string | null;
  usage: ProviderUsage | null;
};

export type MarketsResponse = {
  providers: ProviderStatus[];
  instruments: MarketInfo[];
};

export type PriceResponse = {
  symbol: string;
  provider_symbol: string;
  price: number;
  fetched_at: string;
  fetched_at_ms: number;
  cached: boolean;
  age_seconds: number;
  source: Source;
  market: MarketSession;
};

export type TimeframeCoverage = {
  timeframe: Timeframe;
  count: number;
  first_open_time: number | null;
  last_open_time: number | null;
  first_open_at: string | null;
  last_open_at: string | null;
  missing_candles: number;
  ranges: number;
};

export type CoverageResponse = {
  symbol: string;
  provider_symbol: string;
  source: Source;
  market: MarketSession;
  timeframes: TimeframeCoverage[];
};

export type ApiFailureKind = "offline" | "provider" | "rejected" | "server";

export class ApiFailure extends Error {
  constructor(
    public readonly kind: ApiFailureKind,
    message: string,
    public readonly code: string | null = null,
  ) {
    super(message);
    this.name = "ApiFailure";
  }
}

type ErrorBody = { error?: { code?: string; message?: string } };

async function apiGet<T>(path: string, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, { cache: "no-store", signal });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiFailure("offline", `Can't reach the API at ${API_URL}.`);
  }
  if (res.ok) return (await res.json()) as T;

  let body: ErrorBody = {};
  try {
    body = (await res.json()) as ErrorBody;
  } catch {
    // ignore non-JSON bodies
  }
  const code = body.error?.code ?? null;
  const message = body.error?.message ?? `Request failed (HTTP ${res.status}).`;
  const kind: ApiFailureKind = code?.startsWith("provider_")
    ? "provider"
    : res.status < 500
      ? "rejected"
      : "server";
  throw new ApiFailure(kind, message, code);
}

export const getMarkets = (signal?: AbortSignal) => apiGet<MarketsResponse>("/markets", signal);

export const getPrice = (symbol: string, signal?: AbortSignal) =>
  apiGet<PriceResponse>(`/markets/${encodeURIComponent(symbol)}/price`, signal);

export const getCoverage = (symbol: string, signal?: AbortSignal) =>
  apiGet<CoverageResponse>(`/markets/${encodeURIComponent(symbol)}/coverage`, signal);

export const syncCandles = (symbol: string, timeframe: Timeframe, limit: number) =>
  apiGet<{ count: number }>(
    `/markets/${encodeURIComponent(symbol)}/candles?timeframe=${timeframe}&limit=${limit}`,
  );

/** "2026-12-01 13:05 UTC" */
export function formatUtc(iso: string | null, withSeconds = false): string {
  if (!iso) return "—";
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  const date = `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
  const time = `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}${withSeconds ? `:${pad(d.getUTCSeconds())}` : ""}`;
  return `${date} ${time} UTC`;
}
