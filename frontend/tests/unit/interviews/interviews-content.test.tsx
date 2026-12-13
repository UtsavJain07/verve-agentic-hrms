import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { InterviewsContent } from "@/components/recruiting/interviews/interviews-content";
import type { Interview } from "@/lib/api/types";

import { HR_PERMISSIONS, NOW, TODAY, answer, clientWithClock, interviewSource, ist, pageWrapper, problem, viewerWith } from "../../support/interviews";

const api = vi.hoisted(() => ({ GET: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

type Page = { items: Interview[]; next_cursor: string | null };

/** The API's pages of interviews, by scope and cursor ("mine:" is the first page of mine). */
let pages: Record<string, Page> = {};

const UPCOMING = interviewSource("int-next", { my_seat: "open" });
const DUE = interviewSource("int-due", {
  candidate_name: "Lena Fischer",
  kind: "screening_call",
  starts_at: ist(TODAY, "08:00"),
  ends_at: ist(TODAY, "08:30"),
  my_seat: "open",
});

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  pages = { "mine:": { items: [DUE, UPCOMING], next_cursor: null } };
  api.GET.mockImplementation((path: string, init: { params: { query: { scope: string; cursor: string | null } } }) => {
    if (path === "/recruiting/interviews") {
      const { scope, cursor } = init.params.query;
      return answer(pages[`${scope}:${cursor ?? ""}`] ?? { items: [], next_cursor: null });
    }
    return answer(null, 404);
  });
});

afterEach(() => {
  vi.useRealTimers();
});

/** Renders the page's content; it waits for the viewer, so rendering is awaited. */
async function renderContent(permissions: Parameters<typeof viewerWith>[0] = ["directory.read", "leave.apply"]) {
  await act(async () => {
    render(<InterviewsContent />, { wrapper: pageWrapper(clientWithClock(), viewerWith(permissions)) });
  });
}

function listQueries() {
  return api.GET.mock.calls.filter(([path]) => path === "/recruiting/interviews").map(([, init]) => init.params.query);
}

describe("the interviews page", () => {
  it("shows the viewer's interviews, coming up and past, with the scorecards still due", async () => {
    await renderContent();
    const coming = await screen.findByRole("region", { name: "Coming up" });
    const past = screen.getByRole("region", { name: "Past" });
    expect(within(coming).getAllByTestId("interview-row").map((row) => row.dataset.interviewId)).toEqual(["int-next"]);
    const due = within(past).getByTestId("interview-row");
    expect(due.textContent).toContain("Lena Fischer");
    expect(due.textContent).toContain("Scorecard due");
    expect(screen.queryByRole("group", { name: "Whose interviews" })).toBeNull();
    screen.getByText("Past interviews go back 30 days.");
    expect(listQueries()).toEqual([{ scope: "mine", from: "2026-11-10", cursor: null, limit: 100 }]);
  });

  it("reads every page of a long list", async () => {
    pages = {
      "mine:": { items: [DUE], next_cursor: "page-2" },
      "mine:page-2": { items: [UPCOMING], next_cursor: null },
    };
    await renderContent();
    await screen.findByRole("region", { name: "Coming up" });
    expect(screen.getAllByTestId("interview-row").map((row) => row.dataset.interviewId)).toEqual(["int-next", "int-due"]);
    expect(listQueries().map((query) => query.cursor)).toEqual([null, "page-2"]);
  });

  it("lets people who hire see everyone's, with each panel's progress", async () => {
    pages["all:"] = {
      items: [
        interviewSource("int-team", {
          candidate_name: "Sam Okafor",
          panel: [
            { employee_id: "emp-kabir.shah", name: "Kabir Shah", title: "Engineering Manager", submitted_at: ist(TODAY, "09:00") },
            { employee_id: "emp-tara.bose", name: "Tara Bose", title: "Designer", submitted_at: null },
          ],
        }),
      ],
      next_cursor: null,
    };
    await renderContent(HR_PERMISSIONS);
    const scope = await screen.findByRole("group", { name: "Whose interviews" });
    expect((within(scope).getByRole("radio", { name: "Mine" }) as HTMLInputElement).checked).toBe(true);
    await screen.findByRole("region", { name: "Coming up" });
    expect(screen.queryByText("1 of 2 scorecards in")).toBeNull();

    fireEvent.click(within(scope).getByRole("radio", { name: "Everyone's" }));
    await waitFor(() => expect(screen.getAllByTestId("interview-row").map((row) => row.dataset.interviewId)).toEqual(["int-team"]));
    screen.getByText("1 of 2 scorecards in");
    expect(listQueries().map((query) => query.scope)).toEqual(["mine", "all"]);
  });

  it("shows a failure to load, with a way to try again", async () => {
    api.GET.mockImplementation(() => problem("server-error", 500));
    await renderContent();
    const alert = await screen.findByRole("alert");
    within(alert).getByRole("button", { name: "Try again" });
  });
});
