// @vitest-environment node
import { describe, expect, it, vi } from "vitest";

import { GET } from "@/app/api/health/route";

// Outside a Next.js request there is no connection to wait for.
vi.mock("next/server", () => ({ connection: () => Promise.resolve() }));

describe("web health check", () => {
  it("reports the web server as up, uncached", async () => {
    const response = await GET();
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(await response.json()).toEqual({ status: "ok", service: "web" });
  });
});
