import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { StatusIndicator } from "./status-indicator";

const HEALTH_URL = "http://api.test/health";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("StatusIndicator", () => {
  it("shows Connected when /health returns ok", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ status: "ok" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    render(<StatusIndicator healthUrl={HEALTH_URL} />);

    expect(await screen.findByText("Connected")).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith(HEALTH_URL, expect.anything());
  });

  it("shows Offline when the API cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    render(<StatusIndicator healthUrl={HEALTH_URL} />);

    expect(await screen.findByText("Offline")).toBeTruthy();
    expect(screen.queryByText("Connected")).toBeNull();
  });
});
