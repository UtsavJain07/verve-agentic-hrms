import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { act, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Reviews } from "@/components/performance/reviews";
import AddEmployeeDialog from "@/components/people/add-employee/add-employee-dialog";
import { toPipelineView } from "@/lib/recruiting/mappers";
import { useMoveApplication } from "@/lib/recruiting/mutations";
import { findCard } from "@/lib/recruiting/pipeline";
import { pipelineOptions } from "@/lib/recruiting/queries";
import { clockOptions } from "@/lib/time/queries";

import { cardSource, pipelineSource } from "../../support/recruiting";
import { fakeApi, pageWrapper, testQueryClient, viewerAs, type FakeApi } from "../../support/talent";

/*
 * Pages take "today" from the API's clock, never the browser's. Here the
 * browser's clock reads 1 June 2027 while the API's stands at the anchor date,
 * 26 October 2026, as on the stack the browser journeys run on.
 */

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
vi.mock("motion/react", async () => (await import("../../support/talent")).motionMock);
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }) }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const BROWSER_NOW = Date.UTC(2027, 5, 1, 4, 30);
const API_TODAY = "2026-10-26";
const API_NOW = "2026-10-26T04:30:00.000Z";
const META = { name: "Verve", clock: { frozen: true, now: API_NOW, today: API_TODAY, timezone: "Asia/Kolkata" } };

let fake: FakeApi;

beforeEach(() => {
  vi.useFakeTimers({ now: BROWSER_NOW, toFake: ["Date"] });
  fake = fakeApi();
  network.fetch = (request) => fake.fetch(request);
});

afterEach(() => {
  vi.useRealTimers();
});

/** An answer that arrives only when the test releases it. */
function heldAnswer() {
  let release: (response: Response) => void = () => {};
  const answer = new Promise<Response>((resolve) => {
    release = resolve;
  });
  return { answer, release };
}

/** A query cache that has already read the API's clock. */
function withApiClock(client: QueryClient): QueryClient {
  client.setQueryData(clockOptions().queryKey, { today: API_TODAY, timeZone: "Asia/Kolkata", offsetMs: Date.parse(API_NOW) - BROWSER_NOW });
  return client;
}

describe("HR's review cycles", () => {
  it("wait for the API's clock, then suggest a first cycle in the API's half year", async () => {
    const clock = heldAnswer();
    fake.on("GET", /^\/meta$/, () => clock.answer);
    fake.on("GET", /^\/performance\/cycles$/, () => Response.json([]));
    await act(async () => {
      render(<Reviews />, { wrapper: pageWrapper(testQueryClient(), viewerAs("hr", "Meera Iyer")) });
    });

    expect(await screen.findByText("Loading the review cycles")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "New cycle" })).toBeNull();

    await act(async () => {
      clock.release(Response.json(META));
    });
    fireEvent.click(await screen.findByRole("button", { name: "New cycle" }));
    const dialog = await screen.findByRole("dialog", { name: "New review cycle" });
    // The browser's date would have suggested H1 2027.
    expect((within(dialog).getByLabelText("Name") as HTMLInputElement).value).toBe("H2 2026");
  });
});

describe("the add-employee dialog", () => {
  async function openDialog(client: QueryClient) {
    await act(async () => {
      render(<AddEmployeeDialog onClose={() => Promise.resolve()} />, { wrapper: pageWrapper(client, viewerAs("hr", "Meera Iyer")) });
    });
  }

  const firstWorkingDay = () => (screen.getByLabelText("First working day") as HTMLInputElement).value;

  it("starts the first working day at the API's today", async () => {
    await openDialog(withApiClock(testQueryClient()));

    expect(firstWorkingDay()).toBe(API_TODAY);
  });

  it("fills the first working day in when the API's clock arrives after the dialog opened", async () => {
    const clock = heldAnswer();
    fake.on("GET", /^\/meta$/, () => clock.answer);
    await openDialog(testQueryClient());
    expect(firstWorkingDay()).toBe("");

    await act(async () => {
      clock.release(Response.json(META));
    });

    await waitFor(() => expect(firstWorkingDay()).toBe(API_TODAY));
  });

  it("keeps a first working day typed before the API's clock arrived", async () => {
    const clock = heldAnswer();
    fake.on("GET", /^\/meta$/, () => clock.answer);
    await openDialog(testQueryClient());
    fireEvent.change(screen.getByLabelText("First working day"), { target: { value: "2026-11-02" } });

    await act(async () => {
      clock.release(Response.json(META));
    });

    expect(firstWorkingDay()).toBe("2026-11-02");
  });
});

describe("a card moved on a job's board", () => {
  it("shows the card in its new stage since the API's now, not the browser's", async () => {
    const client = withApiClock(testQueryClient());
    const board = pipelineOptions("req-backend");
    client.setQueryData(board.queryKey, toPipelineView(pipelineSource([cardSource("Ira Kulkarni", "applied")])));
    // The API's answer never comes, so the board keeps showing the move as it was made.
    fake.on("POST", /\/move$/, () => new Promise<Response>(() => {}));
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const { result } = renderHook(() => useMoveApplication("req-backend"), { wrapper });

    act(() => {
      result.current.mutate({ card: { id: "app-ira-kulkarni", version: 1 }, choice: { to: "screening", reason: null, note: null } });
    });

    await waitFor(() => {
      const moved = client.getQueryData(board.queryKey);
      expect(moved && findCard(moved, "app-ira-kulkarni")).toMatchObject({ stage: "screening", pending: true, stageEnteredAt: API_NOW });
    });
  });
});
