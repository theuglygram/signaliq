import { API_URL } from "@/lib/config";

export const MAX_SIGNAL_LENGTH = 2000;

export type Issue = { code: string; message: string; field: string | null };

export type OrderType = "MARKET" | "BUY_STOP" | "SELL_STOP" | "BUY_LIMIT" | "SELL_LIMIT";

export type InstrumentInfo = {
  symbol: string;
  display_name: string;
  price_decimals: number;
  contract_size: number;
  contract_size_assumed: boolean;
  /** "override" when set in apps/api/instruments.override.json */
  contract_size_source?: "default" | "override";
};

export type TakeProfit = {
  index: number;
  price: number;
  reward_points: number | null;
  reward_usd: number | null;
  risk_reward: number | null;
};

export type ParsedSignal = {
  direction: "BUY" | "SELL" | null;
  order_type: OrderType | null;
  instrument: InstrumentInfo | null;
  lot_size: number | null;
  entry: number | null;
  /** "market_pending": MARKET order with no price; entry is the live price when analysed. */
  entry_source: "stated" | "market_pending" | null;
  entry_resolved_price: number | null;
  entry_range: [number, number] | null;
  stop_loss: number | null;
  take_profits: TakeProfit[];
  risk_points: number | null;
  risk_usd: number | null;
  errors: Issue[];
  warnings: Issue[];
  notes: Issue[];
  complete: boolean;
};

export type ParseFailure =
  | { kind: "offline"; message: string }
  | { kind: "rejected"; message: string }
  | { kind: "server"; message: string };

export class ParseError extends Error {
  constructor(public readonly failure: ParseFailure) {
    super(failure.message);
    this.name = "ParseError";
  }
}

type ApiErrorBody = {
  error?: { message?: string; details?: { msg?: string }[] };
};

export async function parseSignal(text: string, signal?: AbortSignal): Promise<ParsedSignal> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}/signals/parse`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ text }),
      cache: "no-store",
      signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ParseError({
      kind: "offline",
      message: `Can't reach the API at ${API_URL}. Start it (scripts\\dev.ps1) and try again.`,
    });
  }

  if (res.ok) return (await res.json()) as ParsedSignal;

  let body: ApiErrorBody = {};
  try {
    body = (await res.json()) as ApiErrorBody;
  } catch {
    // Non-JSON error body; fall through to a generic message.
  }
  const detail = body.error?.details?.[0]?.msg;
  const message = detail ?? body.error?.message ?? `Request failed (HTTP ${res.status}).`;
  throw new ParseError({ kind: res.status < 500 ? "rejected" : "server", message });
}
