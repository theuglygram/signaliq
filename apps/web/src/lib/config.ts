const DEFAULT_API_URL = "http://localhost:8000";

/** Base URL of the SignalIQ API, without a trailing slash. */
export const API_URL = (process.env.NEXT_PUBLIC_API_URL || DEFAULT_API_URL).replace(/\/+$/, "");

export const HEALTH_URL = `${API_URL}/health`;
