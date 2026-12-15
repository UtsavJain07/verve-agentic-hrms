import { act, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { OnboardingBoard } from "@/components/onboarding/onboarding-board";

import { checklistCardSource, myTaskSource, onboardingViewer, TODAY } from "../../support/onboarding";
import { fakeApi, pageWrapper, testQueryClient, withClock, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
vi.mock("next/navigation", () => ({ usePathname: () => "/app/onboarding", useRouter: () => ({ refresh: vi.fn() }) }));

/** An answer the test sends when it chooses, to hold one read back while the others arrive. */
function heldAnswer() {
  let send: (response: Response) => void = () => undefined;
  const answer = new Promise<Response>((resolve) => {
    send = resolve;
  });
  return { answer, send };
}

const TASKS = /^\/onboarding\/tasks$/;
const CHECKLISTS = /^\/onboarding\/checklists\?/;

let fake: FakeApi;

beforeEach(() => {
  fake = fakeApi();
  network.fetch = (request) => fake.fetch(request);
});

async function renderBoard() {
  await act(async () => {
    render(<OnboardingBoard />, { wrapper: pageWrapper(withClock(testQueryClient(), TODAY), onboardingViewer("hr")) });
  });
}

/*
 * Layout shift: the checklists sit below the viewer's tasks, so the board is
 * drawn only once the tasks are known. After that, nothing above the
 * checklists changes, and the section itself is never replaced.
 */
describe("the onboarding board's layout while it loads", () => {
  it("keeps its skeleton until the viewer's tasks arrive, even when the checklists come first", async () => {
    const tasks = heldAnswer();
    fake.on("GET", TASKS, () => tasks.answer);
    fake.on("GET", CHECKLISTS, () => Response.json({ items: [checklistCardSource()], next_cursor: null }));
    await renderBoard();

    // Both reads are on their way at once: holding the board back costs no extra round trip.
    await waitFor(() => expect(fake.sent("GET", CHECKLISTS)).toHaveLength(1));
    expect(fake.sent("GET", TASKS)).toHaveLength(1);
    expect(screen.getByText("Loading your tasks")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Checklists" })).toBeNull();
    expect(screen.queryByTestId("checklist-tile")).toBeNull();

    await act(async () => {
      tasks.send(Response.json([myTaskSource()]));
    });

    const myTasks = await screen.findByRole("region", { name: "My tasks" });
    const checklists = screen.getByRole("region", { name: "Checklists" });
    expect(myTasks.compareDocumentPosition(checklists) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getAllByTestId("checklist-tile")).toHaveLength(1);
    expect(screen.queryByText("Loading your tasks")).toBeNull();
  });

  it("draws the checklists section once, and keeps it while its tiles arrive", async () => {
    const list = heldAnswer();
    fake.on("GET", TASKS, () => Response.json([myTaskSource()]));
    fake.on("GET", CHECKLISTS, () => list.answer);
    await renderBoard();

    const myTasks = await screen.findByRole("region", { name: "My tasks" });
    const checklists = screen.getByRole("region", { name: "Checklists" });
    expect(screen.getByText("Loading the checklists")).toBeTruthy();

    await act(async () => {
      list.send(Response.json({ items: [checklistCardSource()], next_cursor: null }));
    });

    expect(await screen.findAllByTestId("checklist-tile")).toHaveLength(1);
    // The same nodes, not new ones drawn in their place: nothing above the tiles moved.
    expect(screen.getByRole("region", { name: "My tasks" })).toBe(myTasks);
    expect(screen.getByRole("region", { name: "Checklists" })).toBe(checklists);
  });
});
