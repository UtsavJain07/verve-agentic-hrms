import type { ReactNode } from "react";
import { MutationCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CopilotDrawer from "@/components/copilot/copilot-drawer";
import { MEMORY_KEY, forgetRestore } from "@/lib/copilot/memory";
import { useCopilotStore } from "@/lib/copilot/store";

import {
  LEAVE_QUESTION,
  NEXT_RUN_ID,
  ONCALL_QUESTION,
  RUN_ID,
  THREAD_ID,
  cancelled,
  fakeRunStreams,
  json,
  leaveExecutedLog,
  leaveProposalLog,
  onCallLog,
  resetSeq,
  run,
  runSummary,
  thread,
  threadSummary,
} from "../../support/copilot";
import { fakeApi, testQueryClient, type FakeApi } from "../../support/talent";

vi.mock("motion/react", () => import("../../support/motion"));
const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
const address = vi.hoisted(() => ({ path: "/app/leave" }));
vi.mock("next/navigation", () => ({ usePathname: () => address.path, useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }));
// The drawer brings its own cache in the app; here it shares the test's.
vi.mock("@/components/providers/query-provider", () => ({ QueryProvider: ({ children }: { children: ReactNode }) => children }));
// The graph has tests of its own; here only the events it is given matter.
vi.mock("@/components/copilot/mini-graph-slot", () => ({
  MiniGraphSlot: ({ events }: { events: readonly unknown[] }) => <div data-testid="mini-graph-slot" data-events={events.length} />,
}));

let api: FakeApi;
let streams: ReturnType<typeof fakeRunStreams>;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  streams = fakeRunStreams();
  address.path = "/app/leave";
  window.sessionStorage.clear();
  forgetRestore();
  useCopilotStore.setState({ isOpen: false, used: false, threadId: null, lastRunId: null, waiting: false, returnFocus: null });
  api.on("GET", /^\/copilot\/suggestions/, () => json({ prompts: [{ label: "Apply for leave", message: LEAVE_QUESTION }] }));
});

function renderDrawer(client: QueryClient = testQueryClient()) {
  const view = render(
    <QueryClientProvider client={client}>
      <button type="button">Ask Vera</button>
      <CopilotDrawer />
    </QueryClientProvider>,
  );
  return { ...view, client };
}

function openFrom(name = "Ask Vera") {
  const opener = screen.getByRole("button", { name });
  opener.focus();
  act(() => useCopilotStore.getState().open(opener));
  return opener;
}

describe("Vera's drawer", () => {
  it("opens as a dialog named Vera, with the message box focused and prompts for a new conversation", async () => {
    renderDrawer();
    openFrom();
    const dialog = await screen.findByRole("dialog", { name: "Vera" });
    const box = within(dialog).getByRole("textbox", { name: "Message Vera" });
    expect(document.activeElement).toBe(box);
    expect(await within(dialog).findByRole("button", { name: "Apply for leave" })).toBeTruthy();
    expect(api.sent("GET", /^\/copilot\/suggestions\?page=%2Fapp%2Fleave$/)).toHaveLength(1);
  });

  it("starts a conversation with the page it was asked on, then streams the answer and says when it is finished", async () => {
    api.on("POST", /^\/copilot\/threads$/, () => json({ thread: threadSummary({ open_run_id: RUN_ID }), run: run() }, 201));
    api.on("GET", new RegExp(`^/copilot/threads/${THREAD_ID}$`), () =>
      json(thread({ runs: [runSummary({ status: "queued", message: ONCALL_QUESTION })], messages: [] })),
    );
    renderDrawer();
    openFrom();
    const dialog = await screen.findByRole("dialog", { name: "Vera" });
    const box = within(dialog).getByRole("textbox", { name: "Message Vera" });
    fireEvent.change(box, { target: { value: ONCALL_QUESTION } });
    fireEvent.keyDown(box, { key: "Enter" });

    await waitFor(() => expect(api.sent("POST", /^\/copilot\/threads$/)).toHaveLength(1));
    const request = api.sent("POST", /^\/copilot\/threads$/)[0]!;
    expect(await request.json()).toEqual({ message: ONCALL_QUESTION, page: { page: "/app/leave" } });
    expect(request.headers.get("idempotency-key")).toMatch(/^[0-9a-f-]{36}$/);

    await waitFor(() => expect(streams.streams.map((stream) => stream.runId)).toContain(RUN_ID));
    expect(useCopilotStore.getState()).toMatchObject({ threadId: THREAD_ID, lastRunId: RUN_ID });
    expect(within(dialog).getByRole("heading", { name: ONCALL_QUESTION })).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Stop" })).toBeTruthy();

    act(() => streams.of(RUN_ID).emit(...onCallLog()));
    const answer = within(dialog).getByTestId("vera-answer");
    expect(answer.textContent).toContain("Two people are out next week");
    expect(within(answer).getAllByRole("button", { name: /^Source/ })).toHaveLength(2);
    expect(within(dialog).getByTestId("vera-announcer").textContent).toContain("Vera finished.");
    expect(within(dialog).getByRole("group", { name: "Did Vera help?" })).toBeTruthy();
    expect(within(dialog).getByRole("link", { name: "Inspect this run" }).getAttribute("href")).toBe(`/app/vera/runs/${RUN_ID}`);
    expect(within(dialog).getByTestId("mini-graph-slot").dataset.events).toBe(String(onCallLog().length));
    await waitFor(() => expect(api.sent("GET", new RegExp(`^/copilot/threads/${THREAD_ID}$`)).length).toBeGreaterThan(1));
  });

  it("shows the question once when the run has started but the send has not yet reported success", async () => {
    // The mutation reports success only after its settle callbacks, so holding one keeps it pending
    // after the conversation has its run: the window a browser can render in between.
    let settle: () => void = () => {};
    const settled = new Promise<void>((resolve) => {
      settle = resolve;
    });
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity }, mutations: { retry: false } },
      mutationCache: new MutationCache({ onSettled: () => settled }),
    });
    api.on("POST", /^\/copilot\/threads$/, () => json({ thread: threadSummary({ open_run_id: RUN_ID }), run: run() }, 201));
    api.on("GET", new RegExp(`^/copilot/threads/${THREAD_ID}$`), () =>
      json(thread({ runs: [runSummary({ status: "queued", message: ONCALL_QUESTION })], messages: [] })),
    );
    renderDrawer(client);
    openFrom();
    const dialog = await screen.findByRole("dialog", { name: "Vera" });
    const box = within(dialog).getByRole("textbox", { name: "Message Vera" });
    fireEvent.change(box, { target: { value: ONCALL_QUESTION } });
    fireEvent.keyDown(box, { key: "Enter" });

    await waitFor(() => expect(streams.streams.map((stream) => stream.runId)).toContain(RUN_ID));
    const turns = within(dialog).getAllByTestId("vera-turn");
    expect(turns).toHaveLength(1);
    expect(turns[0]!.dataset.status).not.toBe("sending");
    expect(within(dialog).queryByText("Sending…")).toBeNull();
    expect(within(dialog).getAllByRole("heading", { name: ONCALL_QUESTION })).toHaveLength(1);

    await act(async () => {
      settle();
      await settled;
    });
    expect(within(dialog).getAllByTestId("vera-turn")).toHaveLength(1);
  });

  it("brings a waiting proposal back after a reload, from the remembered conversation, and decides it there", async () => {
    window.sessionStorage.setItem(MEMORY_KEY, JSON.stringify({ threadId: THREAD_ID, lastRunId: RUN_ID }));
    api.on("GET", new RegExp(`^/copilot/threads/${THREAD_ID}$`), () => json(thread()));
    api.on("POST", new RegExp(`^/copilot/runs/${RUN_ID}/decisions$`), () => json(run({ status: "running" })));
    renderDrawer();
    openFrom();
    const dialog = await screen.findByRole("dialog", { name: "Vera" });
    await waitFor(() => expect(streams.streams.map((stream) => stream.runId)).toContain(RUN_ID));
    act(() => streams.of(RUN_ID).emit(...leaveProposalLog()));

    const card = within(dialog).getByRole("region", { name: "Your approval is needed" });
    expect(within(card).getByTestId("risk-chip").textContent).toBe("Low risk");
    expect(within(dialog).getByText(/Vera waits for your decision above/)).toBeTruthy();
    // Announced afresh only from here on: what was there before the reload is not read out again.
    expect(within(dialog).getByTestId("vera-announcer").textContent).toBe("");

    fireEvent.click(within(card).getByRole("button", { name: "Approve" }));
    expect((await within(dialog).findByTestId("stamp")).dataset.decision).toBe("approve");
    act(() => streams.of(RUN_ID).emit(...leaveExecutedLog()));
    expect(within(dialog).getByTestId("vera-answer").textContent).toContain("Done: LV-0042 is with Arjun Mehta for approval.");
    expect(within(dialog).getByTestId("vera-announcer").textContent).toBe("Done: LV-0042 is with Arjun Mehta for approval. Vera finished.");
  });

  it("stops the open run", async () => {
    useCopilotStore.setState({ threadId: THREAD_ID, lastRunId: RUN_ID });
    api.on("GET", new RegExp(`^/copilot/threads/${THREAD_ID}$`), () => json(thread({ runs: [runSummary({ status: "running" })] })));
    api.on("POST", new RegExp(`^/copilot/runs/${RUN_ID}/cancel$`), () => json(run({ status: "cancelled" })));
    renderDrawer();
    openFrom();
    const dialog = await screen.findByRole("dialog", { name: "Vera" });
    fireEvent.click(await within(dialog).findByRole("button", { name: "Stop" }));
    await waitFor(() => expect(api.sent("POST", /\/cancel$/)).toHaveLength(1));
    resetSeq(9);
    act(() => streams.of(RUN_ID).emit(cancelled()));
    expect(within(dialog).getByTestId("vera-stopped").textContent).toContain("Stopped.");
    expect(within(dialog).getByRole("button", { name: "Send" })).toBeTruthy();
  });

  it("shows the earlier turns of a conversation as kept, and the latest one live", async () => {
    useCopilotStore.setState({ threadId: THREAD_ID, lastRunId: null });
    api.on("GET", new RegExp(`^/copilot/threads/${THREAD_ID}$`), () =>
      json(
        thread({
          runs: [runSummary({ id: RUN_ID, status: "completed", outcome: "answered", message: ONCALL_QUESTION }), runSummary({ id: NEXT_RUN_ID, status: "queued" })],
          messages: [
            { id: "m1", role: "user", content: ONCALL_QUESTION, run_id: RUN_ID, created_at: "2026-10-22T04:30:00Z" },
            { id: "m2", role: "assistant", content: "Two people are out [2]. The rota holds [1].", run_id: RUN_ID, created_at: "2026-10-22T04:31:00Z" },
          ],
        }),
      ),
    );
    renderDrawer();
    openFrom();
    const dialog = await screen.findByRole("dialog", { name: "Vera" });
    const turns = await within(dialog).findAllByTestId("vera-turn");
    expect(turns).toHaveLength(2);
    expect(turns[0]?.textContent).toContain("Two people are out. The rota holds.");
    expect(turns[0]?.textContent).toContain("Answered");
    expect(within(turns[1]!).getByRole("heading", { name: LEAVE_QUESTION })).toBeTruthy();
    await waitFor(() => expect(useCopilotStore.getState().lastRunId).toBe(NEXT_RUN_ID));
    expect(streams.streams.map((stream) => stream.runId)).toEqual([NEXT_RUN_ID]);
  });

  it("closes on Escape and gives focus back to where it was", async () => {
    renderDrawer();
    const opener = openFrom();
    await screen.findByRole("dialog", { name: "Vera" });
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(useCopilotStore.getState().isOpen).toBe(false);
    await waitFor(() => expect(document.activeElement).toBe(opener));
  });

  it("starts a new conversation on request", async () => {
    useCopilotStore.setState({ threadId: THREAD_ID, lastRunId: RUN_ID });
    api.on("GET", new RegExp(`^/copilot/threads/${THREAD_ID}$`), () => json(thread({ runs: [runSummary({ status: "completed", outcome: "answered" })] })));
    renderDrawer();
    openFrom();
    const dialog = await screen.findByRole("dialog", { name: "Vera" });
    fireEvent.click(within(dialog).getByRole("button", { name: "New conversation" }));
    expect(useCopilotStore.getState()).toMatchObject({ threadId: null, lastRunId: null });
    expect(await within(dialog).findByTestId("vera-empty")).toBeTruthy();
    expect(within(dialog).getByRole("link", { name: "Open on the Vera page" }).getAttribute("href")).toBe("/app/vera");
  });

  it("follows the latest run while closed, so the launcher can show its dot", async () => {
    useCopilotStore.setState({ threadId: THREAD_ID, lastRunId: RUN_ID, used: true });
    renderDrawer();
    await waitFor(() => expect(streams.streams.map((stream) => stream.runId)).toContain(RUN_ID));
    act(() => streams.of(RUN_ID).emit(...leaveProposalLog()));
    expect(useCopilotStore.getState().waiting).toBe(true);
    act(() => streams.of(RUN_ID).emit(...leaveExecutedLog()));
    expect(useCopilotStore.getState().waiting).toBe(false);
  });

  it("gets out of the way when a link leads to another page", async () => {
    const view = renderDrawer();
    openFrom();
    await screen.findByRole("dialog", { name: "Vera" });
    address.path = "/app/vera";
    view.rerender(
      <QueryClientProvider client={view.client}>
        <button type="button">Ask Vera</button>
        <CopilotDrawer />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(useCopilotStore.getState().isOpen).toBe(false));
  });
});
