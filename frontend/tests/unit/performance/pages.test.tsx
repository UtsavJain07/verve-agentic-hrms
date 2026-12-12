import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Goals } from "@/components/performance/goals";
import { NineBox } from "@/components/performance/ninebox";
import { Reviews } from "@/components/performance/reviews";
import type { Viewer } from "@/lib/session/viewer";

import {
  candidateSource,
  cycleSource,
  employee,
  fakeApi,
  goalSource,
  keyResultSource,
  pageWrapper,
  placementSource,
  reviewSource,
  testQueryClient,
  viewerAs,
  withClock,
  type FakeApi,
} from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
vi.mock("motion/react", async () => (await import("../../support/talent")).motionMock);
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

let fake: FakeApi;

const ACTIVE = cycleSource("c-h2", { name: "H2 2026", status: "active" });
const CLOSED = cycleSource("c-h1", {
  name: "H1 2026",
  kind: "h1",
  starts_on: "2026-01-01",
  ends_on: "2026-06-30",
  self_due: "2026-06-15",
  manager_due: "2026-06-30",
  status: "closed",
});

beforeEach(() => {
  fake = fakeApi();
  network.fetch = (request) => fake.fetch(request);
  fake.on("GET", /^\/performance\/cycles$/, () => Response.json([CLOSED, ACTIVE]));
});

async function renderPage(page: React.ReactElement, viewer: Viewer) {
  await act(async () => {
    render(page, { wrapper: pageWrapper(withClock(testQueryClient()), viewer) });
  });
}

describe("the goals page", () => {
  it("shows the viewer's goals in the current cycle, and checks in with the version it read", async () => {
    fake.on("GET", /^\/performance\/goals\?/, () => Response.json({ items: [goalSource("g1", { cycle_id: "c-h2" })], next_cursor: null }));
    fake.on("PATCH", /^\/performance\/key-results\/g1-kr-1$/, () =>
      Response.json({ ...keyResultSource("g1-kr-1", { current_value: "8.00", progress: "40.0", version: 2 }), goal_id: "g1" }),
    );
    await renderPage(<Goals />, viewerAs("employee"));

    const card = await screen.findByTestId("goal-card");
    expect(within(card).getByRole("heading", { name: "Make payroll questions rare" })).toBeTruthy();
    expect(within(card).getByText("H2 2026")).toBeTruthy();
    const [list] = fake.sent("GET", /^\/performance\/goals\?/);
    expect(new URL(list!.url).searchParams.get("scope")).toBe("mine");
    expect(new URL(list!.url).searchParams.get("cycle")).toBe("c-h2");
    // An employee has only their own goals, so there is no choice of whose.
    expect(screen.queryByRole("group", { name: "Whose goals" })).toBeNull();
    expect(screen.getByRole("button", { name: "Add goal" })).toBeTruthy();

    fireEvent.click(within(card).getByRole("button", { name: "Check in on Payslip questions answered within a day" }));
    fireEvent.change(within(card).getByLabelText("Where “Payslip questions answered within a day” stands now"), { target: { value: "8" } });
    await act(async () => {
      fireEvent.click(within(card).getByRole("button", { name: "Save" }));
    });

    const [patch] = fake.sent("PATCH", /key-results/);
    expect(patch?.headers.get("if-match")).toBe('"1"');
    expect(await patch?.json()).toEqual({ current_value: "8" });
  });

  it("lets a manager switch to their team's goals, grouped by person", async () => {
    fake.on("GET", /^\/people\?/, () => Response.json({ items: [], next_cursor: null }));
    fake.on("GET", /^\/performance\/goals\?.*scope=mine/, () => Response.json({ items: [], next_cursor: null }));
    fake.on("GET", /^\/performance\/goals\?.*scope=team/, () =>
      Response.json({ items: [goalSource("g2", { employee: employee("Priya Nair"), cycle_id: "c-h2", can_edit: true })], next_cursor: null }),
    );
    await renderPage(<Goals />, viewerAs("manager", "Arjun Mehta"));

    expect(await screen.findByText(/You have no goals here yet/)).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("radio", { name: "My team" }));
    });

    expect(await screen.findByRole("heading", { name: "Priya Nair" })).toBeTruthy();
    expect(fake.sent("GET", /^\/people\?/)[0]?.url).toContain("manager_id=emp-arjun-mehta");
  });
});

describe("the reviews page", () => {
  it("offers an employee their self review while it is due, and nothing to write", async () => {
    fake.on("GET", /^\/performance\/cycles\/c-h2\/reviews\?.*scope=mine/, () =>
      Response.json({ items: [reviewSource("r1", { cycle_id: "c-h2", can_submit_self: true })], next_cursor: null }),
    );
    fake.on("GET", /^\/performance\/cycles\/c-h2\/reviews\?.*scope=to_write/, () => Response.json({ items: [], next_cursor: null }));
    await renderPage(<Reviews />, viewerAs("employee"));

    expect(await screen.findByRole("heading", { name: "My review · H2 2026" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Submit self review" })).toBeTruthy();
    expect(screen.queryByTestId("reviews-to-write")).toBeNull();
    expect(screen.queryByTestId("cycle-admin")).toBeNull();
    expect((screen.getByLabelText("Review cycle") as HTMLSelectElement).value).toBe("c-h2");
  });

  it("shows a closed self review as read-only when the API no longer takes it", async () => {
    fake.on("GET", /^\/performance\/cycles\/c-h2\/reviews\?.*scope=mine/, () =>
      Response.json({ items: [reviewSource("r1", { cycle_id: "c-h2", can_submit_self: false })], next_cursor: null }),
    );
    fake.on("GET", /^\/performance\/cycles\/c-h2\/reviews\?.*scope=to_write/, () => Response.json({ items: [], next_cursor: null }));
    await renderPage(<Reviews />, viewerAs("employee"));

    expect(await screen.findByText("Your self review cannot be submitted right now.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Submit self review" })).toBeNull();
  });

  it("gives HR the reviews they write and the cycle admin", async () => {
    const waiting = reviewSource("r2", {
      cycle_id: "c-h2",
      employee: employee("Rohan Kapoor", { title: "Finance Lead" }),
      reviewer: null,
      status: "manager_pending",
      self_rating: 4,
      self_text: "A steady half year with the close done on time.",
      self_submitted_at: "2026-12-05T05:00:00Z",
      can_submit_manager: true,
    });
    fake.on("GET", /^\/performance\/cycles\/c-h2\/reviews\?.*scope=mine/, () => Response.json({ items: [], next_cursor: null }));
    fake.on("GET", /^\/performance\/cycles\/c-h2\/reviews\?.*scope=to_write/, () => Response.json({ items: [waiting], next_cursor: null }));
    await renderPage(<Reviews />, viewerAs("hr", "Meera Iyer"));

    expect(await screen.findByRole("button", { name: "Write assessment for Rohan Kapoor" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Cycles" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "New cycle" })).toBeTruthy();
  });
});

describe("the 9-box page", () => {
  const board = {
    cycle_id: "c-h1",
    department_id: null,
    placements: [{ ...placementSource("Priya Nair", 2, 2, 1), id: "p1", cycle_id: "c-h1", note: null, placed_at: "2026-07-02T05:00:00Z" }],
    unplaced: [candidateSource("Kabir Shah", 3)],
  };

  it("opens on the newest closed cycle and moves someone by keyboard with If-Match", async () => {
    fake.on("GET", /^\/performance\/ninebox\?cycle=c-h1$/, () => Response.json(board));
    fake.on("PUT", /^\/performance\/ninebox\/c-h1\/emp-priya-nair$/, () =>
      Response.json({ ...board.placements[0], performance: 3, potential: 3, version: 2 }),
    );
    await renderPage(<NineBox />, viewerAs("manager", "Arjun Mehta"));

    expect(await screen.findAllByTestId("ninebox-cell")).toHaveLength(9);
    expect((screen.getByLabelText("Review cycle") as HTMLSelectElement).value).toBe("c-h1");
    // A manager's board is their own team: no department filter.
    expect(screen.queryByLabelText("Department")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Priya Nair" }));
    const dialog = await screen.findByRole("dialog", { name: "Move Priya Nair" });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Star: High performer, high potential" }));
    });

    const [put] = fake.sent("PUT", /ninebox/);
    expect(put?.headers.get("if-match")).toBe('"1"');
    expect(await put?.json()).toEqual({ performance: 3, potential: 3 });
    expect(screen.getByTestId("ninebox-announcement").textContent).toBe("Moved Priya Nair to High performer, high potential.");
  });

  it("gives HR a department filter", async () => {
    fake.on("GET", /^\/performance\/ninebox\?/, () => Response.json(board));
    fake.on("GET", /^\/departments$/, () => Response.json([{ id: "d-eng", name: "Engineering", code: "ENG", hue: 20, head: null, headcount: 12 }]));
    await renderPage(<NineBox />, viewerAs("hr", "Meera Iyer"));

    const filter = await screen.findByLabelText("Department");
    expect(await within(filter).findByRole("option", { name: "Engineering" })).toBeTruthy();
  });

  it("waits for a started cycle", async () => {
    fake.on("GET", /^\/performance\/cycles$/, () => Response.json([cycleSource("c-next", { status: "draft" })]));
    await renderPage(<NineBox />, viewerAs("manager", "Arjun Mehta"));

    expect(await screen.findByText("The 9-box opens once a review cycle has started.")).toBeTruthy();
  });
});
