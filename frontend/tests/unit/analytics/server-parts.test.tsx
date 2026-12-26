import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Dashboards } from "@/components/analytics/dashboards";
import { PinFocus } from "@/components/analytics/pin-focus";
import { ResultChart } from "@/components/analytics/result-chart";
import { PinnedCharts, PinnedTiles } from "@/components/command-center/pinned-charts";
import type { PageApi } from "@/lib/server/page-api";
import type { Viewer } from "@/lib/session/viewer";

import { attritionBar } from "../charts/fixtures";
import { TILES, answer, pin, problem, tile, viewerAs } from "./support";

/* The server's view of the API, and who the session cookie says is signed in. */
const server = vi.hoisted(() => ({ GET: vi.fn(), viewer: null as Viewer | null }));
vi.mock("@/lib/server/page-api", async () => {
  const { settle } = await import("@/lib/api/request");
  return { pageApi: async () => ({ GET: server.GET }), load: (request: Parameters<typeof settle>[0]) => settle(request) };
});
vi.mock("@/lib/server/viewer", () => ({ getViewer: async () => server.viewer }));

/* The browser's API client and router, for the unpin button. */
const api = vi.hoisted(() => ({ DELETE: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));
const router = vi.hoisted(() => ({ replace: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

const serverApi = { GET: server.GET } as unknown as PageApi;

beforeEach(() => {
  server.GET.mockReset();
  server.viewer = viewerAs("hr");
  api.DELETE.mockReset();
  router.replace.mockReset();
});

describe("ResultChart", () => {
  it("draws the rows under the API's title", () => {
    render(<ResultChart id="t" title="Leavers by department, last four quarters" chart={attritionBar.spec} result={{ columns: [...attritionBar.columns], rows: attritionBar.rows.map((row) => [...row]), row_count: 2 }} problem={null} headingLevel={3} />);
    const figure = screen.getByRole("figure", { name: "Leavers by department, last four quarters" });
    expect(within(figure).getByRole("heading", { level: 3 }).textContent).toBe("Leavers by department, last four quarters");
  });

  it("keeps the title and gives the reason when the query could not run", () => {
    render(<ResultChart id="t" title="Leavers by department" chart={attritionBar.spec} result={null} problem="no longer available" headingLevel={3} />);
    expect(screen.queryByRole("figure")).toBeNull();
    expect(screen.getByRole("heading", { level: 3, name: "Leavers by department" })).toBeTruthy();
    expect(screen.getByTestId("chart-unavailable").textContent).toContain("No longer available.");
  });
});

describe("the dashboards", () => {
  it("draws every tile the API sends, in its order, with the day they describe", async () => {
    server.GET.mockImplementation(() => answer({ as_of: "2026-12-14", tiles: [...TILES, tile("attendance", attritionBar, "the query took too long")] }));
    render(await Dashboards());

    expect(server.GET).toHaveBeenCalledWith("/analytics/dashboards");
    const section = screen.getByRole("region", { name: "Dashboards" });
    expect(section.textContent).toContain("As of 14 Dec 2026");
    const tiles = within(section).getAllByTestId("dashboard-tile");
    expect(tiles.map((item) => item.getAttribute("data-dashboard"))).toEqual(["headcount", "attrition", "leave_utilisation", "payroll_cost", "attendance"]);
    expect(within(tiles[1]!).getByRole("figure", { name: "Leavers by department" })).toBeTruthy();
    expect(tiles[4]!.textContent).toContain("The query took too long.");
  });

  it("shows the problem when the API refuses", async () => {
    server.GET.mockImplementation(() => problem("forbidden", 403));
    render(await Dashboards());
    expect(screen.queryByRole("region", { name: "Dashboards" })).toBeNull();
  });
});

describe("a pin opened from the Command Center", () => {
  const params = (value: Record<string, string>) => Promise.resolve(value);

  it("is nothing without a pin in the address, or for someone who cannot use Analytics", async () => {
    expect(await PinFocus({ searchParams: params({}) })).toBeNull();
    server.viewer = viewerAs("employee");
    expect(await PinFocus({ searchParams: params({ pin: "pin-2" }) })).toBeNull();
    expect(server.GET).not.toHaveBeenCalled();
  });

  it("shows the pin run again, with its SQL and the button that unpins it", async () => {
    server.GET.mockImplementation(() => answer([pin("pin-1"), pin("pin-2")]));
    render((await PinFocus({ searchParams: params({ pin: "pin-2" }) }))!);

    const section = screen.getByRole("region", { name: "Pinned chart" });
    expect(within(section).getByRole("figure", { name: "Leavers by department" })).toBeTruthy();
    expect(within(section).getByTestId("sql-text").textContent).toContain("analytics.attrition_monthly");
    expect(section.textContent).toContain("2 rows, run again for you just now.");
  });

  it("unpins, then goes back to Analytics without it", async () => {
    server.GET.mockImplementation(() => answer([pin("pin-2")]));
    api.DELETE.mockImplementation(() => answer(undefined, 204));
    render((await PinFocus({ searchParams: params({ pin: "pin-2" }) }))!);

    fireEvent.click(await screen.findByRole("button", { name: "Unpin from Command Center" }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/app/analytics", { scroll: false }));
    expect(api.DELETE).toHaveBeenCalledWith("/analytics/pins/{pin_id}", { params: { path: { pin_id: "pin-2" } } });
  });

  it("stays and says why when unpinning fails", async () => {
    server.GET.mockImplementation(() => answer([pin("pin-2")]));
    api.DELETE.mockImplementation(() => problem("service-unavailable", 503));
    render((await PinFocus({ searchParams: params({ pin: "pin-2" }) }))!);

    fireEvent.click(await screen.findByRole("button", { name: "Unpin from Command Center" }));
    expect((await screen.findByRole("alert")).textContent).not.toBe("");
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("says so when the pin is gone", async () => {
    server.GET.mockImplementation(() => answer([pin("pin-1")]));
    render((await PinFocus({ searchParams: params({ pin: "pin-9" }) }))!);
    expect(screen.getByRole("region", { name: "Pinned chart" }).textContent).toContain("That chart is not pinned any more.");
  });
});

describe("the Command Center's pinned charts", () => {
  it("are not there for someone who cannot use Analytics", () => {
    expect(PinnedCharts({ viewer: viewerAs("employee"), api: serverApi })).toBeNull();
  });

  it("draws each pin, links it to Analytics, and keeps the tile of one that is no longer available", async () => {
    server.GET.mockImplementation(() => answer([pin("pin-1"), pin("pin-2", "no longer available")]));
    render(await PinnedTiles({ api: serverApi }));

    const section = screen.getByRole("region", { name: "Pinned charts" });
    expect(section.textContent).toContain("2 of 8");
    const tiles = within(section).getAllByTestId("pinned-chart");
    expect(within(tiles[0]!).getByRole("figure", { name: "Leavers by department" })).toBeTruthy();
    expect(within(tiles[0]!).getByRole("link", { name: "Open in Analytics: Leavers by department" }).getAttribute("href")).toBe("/app/analytics?pin=pin-1");
    expect(within(tiles[1]!).queryByRole("figure")).toBeNull();
    expect(tiles[1]!.textContent).toContain("No longer available.");
  });

  it("invite a first pin when there is none", async () => {
    server.GET.mockImplementation(() => answer([]));
    render(await PinnedTiles({ api: serverApi }));
    expect(screen.getByRole("link", { name: "Ask your data" }).getAttribute("href")).toBe("/app/analytics?ask=1");
  });

  it("say so when they cannot be loaded, without failing the page", async () => {
    server.GET.mockImplementation(() => problem("service-unavailable", 503));
    render(await PinnedTiles({ api: serverApi }));
    expect(screen.getByRole("region", { name: "Pinned charts" }).textContent).toContain("could not be loaded");
  });
});
