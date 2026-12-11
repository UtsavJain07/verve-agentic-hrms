import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CompactHealth } from "@/components/status/compact-health";
import { CompactHealthCard } from "@/components/status/compact-health-card";
import { StatusBoard } from "@/components/status/status-board";
import { StatusBoardSkeleton } from "@/components/status/status-skeletons";

import { META, UPSTREAM_DOWN, readyReport } from "../../support/fixtures";

/** What the fake network answers, per proxy path. An Error means no answer at all. */
const network = vi.hoisted(() => ({ answers: new Map<string, () => Response | Error>() }));

// The app's client, pointed at a fake network instead of the real proxy.
vi.mock("@/lib/api/client", async () => {
  const { default: createClient } = await import("openapi-fetch");
  return {
    api: createClient({
      baseUrl: "http://web.test/api/proxy",
      fetch: (request: Request) => {
        const answer = network.answers.get(new URL(request.url).pathname)?.() ?? new Response(null, { status: 404 });
        return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer);
      },
    }),
  };
});

const json = (body: unknown, status = 200, contentType = "application/json") => () =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": contentType } });

function renderWithQueries(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

async function bannerInState(state: string) {
  const banner = screen.getByTestId("overall-status");
  await vi.waitFor(() => expect(banner.getAttribute("data-state")).toBe(state));
  return banner;
}

function checkTile(id: string) {
  return within(screen.getByTestId(`check-${id}`));
}

beforeEach(() => {
  network.answers.clear();
});

describe("StatusBoard", () => {
  it("starts in a checking state with tile skeletons", () => {
    renderWithQueries(<StatusBoard webVersion="0.1.0" />);
    expect(screen.getByTestId("overall-status").getAttribute("data-state")).toBe("checking");
    expect(screen.getByText("Checking systems")).toBeTruthy();
    expect(screen.queryByTestId("check-web")).toBeNull();
  });

  it("shows every check as operational when the whole stack is up", async () => {
    network.answers.set("/api/proxy/health/ready", json(readyReport()));
    network.answers.set("/api/proxy/meta", json(META));

    renderWithQueries(<StatusBoard webVersion="0.1.0" />);

    const banner = await bannerInState("operational");
    const liveRegion = banner.querySelector("[aria-live='polite']");
    expect(liveRegion?.textContent).toContain("All systems operational");
    for (const id of ["web", "api", "database", "migrations", "redis", "jobs"]) {
      expect(checkTile(id).getByText("Operational")).toBeTruthy();
    }
    expect(checkTile("jobs").getByText("Workers")).toBeTruthy();
    expect(checkTile("migrations").getAllByText("0001")).toHaveLength(2);
    expect(await screen.findByText("Thursday, 10 December 2026")).toBeTruthy();
    expect(screen.getByText("0123456")).toBeTruthy();
    expect(screen.getByText("Development")).toBeTruthy();
  });

  it("explains an unreachable API (the proxy's 502) without blaming the other checks", async () => {
    network.answers.set("/api/proxy/health/ready", json(UPSTREAM_DOWN, 502, "application/problem+json"));
    network.answers.set("/api/proxy/meta", json(UPSTREAM_DOWN, 502, "application/problem+json"));

    renderWithQueries(<StatusBoard webVersion="0.1.0" />);

    const banner = await bannerInState("unreachable");
    expect(within(banner).getByRole("heading", { name: "API unreachable" })).toBeTruthy();
    expect(checkTile("web").getByText("Operational")).toBeTruthy();
    expect(checkTile("api").getByText("Failing")).toBeTruthy();
    expect(checkTile("api").getByText("unreachable")).toBeTruthy();
    for (const id of ["database", "migrations", "redis", "jobs"]) {
      expect(checkTile(id).getByText("Unknown")).toBeTruthy();
    }
    expect(await screen.findByTestId("meta-unavailable")).toBeTruthy();
    expect(screen.getByText(/could not reach the Verve API/)).toBeTruthy();
  });

  it("shows what blocks readiness when the API answers 503", async () => {
    const report = readyReport({
      status: "not_ready",
      checks: {
        ...readyReport().checks,
        migrations: { status: "pending", latency_ms: 1.2, detail: "migrations pending", current: null, head: "0001" },
      },
    });
    network.answers.set("/api/proxy/health/ready", json(report, 503));
    network.answers.set("/api/proxy/meta", json(META));

    renderWithQueries(<StatusBoard webVersion="0.1.0" />);

    const banner = await bannerInState("not_ready");
    expect(within(banner).getByText(/Migrations \(migrations pending\)/)).toBeTruthy();
    expect(checkTile("migrations").getByText("Pending")).toBeTruthy();
    expect(checkTile("migrations").getByText("none")).toBeTruthy();
  });

  it("shows a missing worker as degraded, not down", async () => {
    const report = readyReport({
      status: "degraded",
      checks: {
        ...readyReport().checks,
        jobs: { status: "degraded", latency_ms: 2.4, detail: "no worker running", last_heartbeat_at: null, workers: 0 },
      },
    });
    network.answers.set("/api/proxy/health/ready", json(report));
    network.answers.set("/api/proxy/meta", json(META));

    renderWithQueries(<StatusBoard webVersion="0.1.0" />);

    const banner = await bannerInState("degraded");
    expect(within(banner).getByText(/Jobs \(no worker running\)/)).toBeTruthy();
    expect(checkTile("jobs").getByText("Degraded")).toBeTruthy();
    expect(checkTile("jobs").queryByText("Failing")).toBeNull();
    expect(checkTile("jobs").getByText("never")).toBeTruthy();
    expect(checkTile("api").getByText("Operational")).toBeTruthy();
  });

  it("says so when the browser gets no answer at all", async () => {
    network.answers.set("/api/proxy/health/ready", () => new TypeError("Failed to fetch"));
    network.answers.set("/api/proxy/meta", () => new TypeError("Failed to fetch"));

    renderWithQueries(<StatusBoard webVersion="0.1.0" />);

    const banner = await bannerInState("offline");
    expect(within(banner).getByRole("heading", { name: "Connection lost" })).toBeTruthy();
    expect(checkTile("web").getByText("Failing")).toBeTruthy();
  });
});

describe("CompactHealth", () => {
  it("summarises the same verdict and links to the full status page", async () => {
    network.answers.set("/api/proxy/health/ready", json(UPSTREAM_DOWN, 502, "application/problem+json"));

    renderWithQueries(<CompactHealth />);

    const summary = screen.getByTestId("compact-health");
    await vi.waitFor(() => expect(summary.getAttribute("data-state")).toBe("unreachable"));
    expect(within(summary).getByText("API unreachable")).toBeTruthy();
    expect(within(summary).getByRole("link", { name: "Open the status page" }).getAttribute("href")).toBe("/status");
  });

  it("lists every part by name before the first answer, so the tile keeps its size", () => {
    render(<CompactHealthCard state="checking" components={null} />);

    const summary = within(screen.getByTestId("compact-health"));
    expect(summary.getByText("Checking systems")).toBeTruthy();
    for (const name of ["Web", "API", "Database", "Migrations", "Redis", "Jobs"]) {
      expect(summary.getByText(name)).toBeTruthy();
    }
  });
});

describe("StatusBoardSkeleton", () => {
  it("tells screen readers the board is loading, and nothing else", () => {
    render(<StatusBoardSkeleton />);
    expect(screen.getByRole("status").textContent).toBe("Loading system status");
  });
});
