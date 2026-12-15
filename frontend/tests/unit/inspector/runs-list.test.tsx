import { Suspense } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NuqsTestingAdapter, type UrlUpdateEvent } from "nuqs/adapters/testing";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { toRunsQuery } from "@/components/copilot/inspector/runs-filters";
import { RunsList } from "@/components/copilot/inspector/runs-list";
import { ViewerProvider } from "@/components/session/viewer-provider";
import type { CopilotRunSummary } from "@/lib/api/types";
import type { Viewer } from "@/lib/session/viewer";

import { viewerAs } from "../../support/talent";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

const PRIYA_USER = "0193a7c2-0000-7000-8000-00000000c001";
const ARJUN_USER = "0193a7c2-0000-7000-8000-00000000c002";

function summary(id: string, overrides: Partial<CopilotRunSummary> = {}): CopilotRunSummary {
  return {
    id,
    thread_id: "0193a7c2-0000-7000-8000-0000000b0001",
    user_id: PRIYA_USER,
    user_name: "Priya Nair",
    message: "apply casual leave next Thu–Fri",
    status: "completed",
    outcome: "executed",
    route: "single",
    queued_at: "2026-10-26T05:30:00Z",
    started_at: "2026-10-26T05:30:00Z",
    ended_at: "2026-10-26T05:31:02Z",
    usage: { calls: 3, tokens_in: 2100, tokens_out: 260, active_ms: 1800, budget_calls: 8, budget_tokens: 6000 },
    sandbox_of: null,
    ...overrides,
  };
}

const RUNS = [
  summary("0193a7c2-0000-7000-8000-0000000a0001"),
  summary("0193a7c2-0000-7000-8000-0000000a0002", {
    user_id: ARJUN_USER,
    user_name: "Arjun Mehta",
    message: "who is out next week and does that break our on-call policy?",
    outcome: "answered",
    route: "multi",
    usage: { calls: 4, tokens_in: 3000, tokens_out: 420, active_ms: 2600, budget_calls: 8, budget_tokens: 6000 },
  }),
];

let runs: CopilotRunSummary[];

function listQueries(): Record<string, unknown>[] {
  return api.GET.mock.calls.filter(([path]) => path === "/copilot/runs").map(([, init]) => init.params.query);
}

async function renderAs(viewer: Viewer, searchParams = "") {
  const onUrlUpdate = vi.fn<(event: UrlUpdateEvent) => void>();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => {
    render(
      <ViewerProvider viewer={Promise.resolve(viewer)}>
        <QueryClientProvider client={client}>
          <NuqsTestingAdapter searchParams={searchParams} onUrlUpdate={onUrlUpdate} hasMemory>
            <Suspense fallback={<p>Loading</p>}>
              <RunsList />
            </Suspense>
          </NuqsTestingAdapter>
        </QueryClientProvider>
      </ViewerProvider>,
    );
  });
  return { onUrlUpdate };
}

beforeEach(() => {
  api.GET.mockReset();
  runs = RUNS;
  api.GET.mockImplementation((_path: string, init: { params: { query: { user_id?: string } } }) => {
    const { user_id: userId } = init.params.query;
    return answer({ items: runs.filter((run) => !userId || run.user_id === userId), next_cursor: null });
  });
});

describe("the runs list", () => {
  it("lists each run with how it went and what it spent, opening into the Inspector", async () => {
    runs = [RUNS[0]!];
    await renderAs(viewerAs("employee"));
    const [row] = await screen.findAllByTestId("run-row");
    const cells = within(row!)
      .getAllByRole("cell")
      .map((cell) => cell.textContent);
    expect(cells.slice(0, 7)).toEqual(["apply casual leave next Thu–Fri", "Completed", "Carried out", "One specialist", "3", "2,360", "1.8 s"]);
    expect(within(row!).getByRole("link", { name: "apply casual leave next Thu–Fri" }).getAttribute("href")).toBe("/app/vera/runs/0193a7c2-0000-7000-8000-0000000a0001");
    // People see their own runs only, so there is no person to show.
    expect(screen.queryByRole("columnheader", { name: "Person" })).toBeNull();
    expect(screen.getByRole("table").querySelector("caption")!.textContent).toBe("Your runs, newest first");
  });

  it("filters by status and outcome through the address", async () => {
    const { onUrlUpdate } = await renderAs(viewerAs("employee"));
    await screen.findAllByTestId("run-row");
    fireEvent.change(screen.getByLabelText("Outcome"), { target: { value: "answered" } });

    await waitFor(() => expect(listQueries().at(-1)).toMatchObject({ outcome: "answered" }));
    expect(onUrlUpdate.mock.calls.at(-1)![0].queryString).toBe("?outcome=answered");
  });

  it("lets an admin narrow the list to one person by their name", async () => {
    const { onUrlUpdate } = await renderAs(viewerAs("admin", "Kabir Shah"));
    const table = await screen.findByRole("table");
    expect(within(table).getByRole("columnheader", { name: "Person" })).toBeTruthy();
    expect(table.querySelector("caption")!.textContent).toBe("Everyone's runs, newest first");

    fireEvent.click(within(table).getByRole("button", { name: "Arjun Mehta: show only their runs" }));

    await waitFor(() => expect(listQueries().at(-1)).toMatchObject({ user_id: ARJUN_USER }));
    expect(onUrlUpdate.mock.calls.at(-1)![0].searchParams.get("person")).toBe(ARJUN_USER);
    await waitFor(() => expect(screen.getAllByTestId("run-row")).toHaveLength(1));
    expect(screen.getByTestId("person-filter").textContent).toContain("Arjun Mehta");
    fireEvent.click(screen.getByRole("button", { name: "Show everyone's runs" }));
    await waitFor(() => expect(screen.getAllByTestId("run-row")).toHaveLength(2));
  });

  it("never sends a person filter for someone who is not an admin", async () => {
    await renderAs(viewerAs("manager", "Arjun Mehta"), `?person=${PRIYA_USER}`);
    await screen.findAllByTestId("run-row");
    expect(listQueries().every((query) => query.user_id === undefined)).toBe(true);
    expect(toRunsQuery({ status: null, outcome: null, person: "not-an-id" }, true)).toEqual({});
  });

  it("leads to Vera when there is no run yet", async () => {
    runs = [];
    await renderAs(viewerAs("employee"));
    expect(await screen.findByRole("heading", { name: "No runs yet" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Ask Vera" }).getAttribute("href")).toBe("/app/vera");
  });
});
