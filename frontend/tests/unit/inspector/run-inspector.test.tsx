import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RunInspector } from "@/components/copilot/inspector/run-inspector";
import { parseRunEvent } from "@/components/copilot/inspector/use-run-events";
import type { CopilotRunDetail } from "@/lib/api/types";
import type { RunEvent } from "@/lib/copilot/graph";
import type { ResumableEventSourceOptions } from "@/lib/notifications/resumable-event-source";

import { ACTION_ID, RUN_ID, call, leaveAction, leaveRunDone, leaveRunWaiting } from "../copilot-graph/run-logs";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

const router = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

/* The run's stream, held by the test: it delivers events when the test says so. */
const streams = vi.hoisted(() => [] as { options: ResumableEventSourceOptions; closed: boolean }[]);
vi.mock("@/lib/notifications/resumable-event-source", () => ({
  ResumableEventSource: class {
    private readonly stream: { options: ResumableEventSourceOptions; closed: boolean };
    constructor(options: ResumableEventSourceOptions) {
      this.stream = { options, closed: false };
      streams.push(this.stream);
    }
    start() {
      this.stream.options.onStateChange?.("open");
    }
    close() {
      this.stream.closed = true;
    }
  },
}));

function deliver(events: readonly RunEvent[]) {
  const stream = streams.at(-1)!;
  act(() => {
    for (const event of events) {
      stream.options.onMessage({ event: event.type, data: JSON.stringify(event), id: String(event.seq) });
    }
  });
}

/** Lets the replay's timers run: each event is applied, then the next one's timer set, one step at a time. */
function runTimers(times: number, ms: number) {
  for (let index = 0; index < times; index += 1) {
    act(() => {
      vi.advanceTimersByTime(ms);
    });
  }
}

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

function problem(slug: string, status: number) {
  return answer({ type: `urn:verve:problem:${slug}`, title: slug, status }, status);
}

const THREAD_ID = "0193a7c2-0000-7000-8000-0000000b0001";
const AT = "2026-10-26T05:30:00Z";

function leaveRunDetail(overrides: Partial<CopilotRunDetail> = {}): CopilotRunDetail {
  return {
    id: RUN_ID,
    thread_id: THREAD_ID,
    message: "apply casual leave next Thu–Fri",
    status: "completed",
    outcome: "executed",
    route: { intent: "apply for casual leave", needs_plan: false, route: "single", specialists: ["time"], standalone_question: "Apply casual leave on 29 and 30 Oct" },
    queued_at: AT,
    started_at: AT,
    ended_at: "2026-10-26T05:31:02Z",
    position: null,
    usage: { calls: 3, tokens_in: 2100, tokens_out: 260, active_ms: 1800, budget_calls: 8, budget_tokens: 6000 },
    actions: [
      leaveAction({
        status: "executed",
        result: { action_id: ACTION_ID, tool: "request_leave", ok: true, code: "LV-0061", status: "pending", approver: "Arjun Mehta", link: "/app/leave" },
      }),
    ],
    steps: [
      { node: "load_context", started_seq: 3, ended_seq: 4, at: AT, ms: 12, calls: [], tools: [], verdicts: [] },
      { node: "route", started_seq: 7, ended_seq: 8, at: AT, ms: 140, calls: [call()], tools: [], verdicts: [] },
      {
        node: "specialist",
        specialist: "time",
        started_seq: 9,
        ended_seq: 14,
        at: AT,
        ms: 300,
        calls: [call({ purpose: "specialist", prompt_id: "copilot.specialist", prompt_version: 2, ms: 260 })],
        tools: [{ call_id: "c1", tool: "leave_balance", ok: true, summary: "Casual leave: 8 days left", ms: 30 }],
        verdicts: [],
      },
      { node: "verify", started_seq: 18, ended_seq: 19, at: AT, ms: 25, calls: [], tools: [], verdicts: [{ check: "citations", ok: true, detail: "Every sentence cites a source.", sentence: 0 }] },
    ],
    checkpoints: [
      { id: "cp-1", step: 1, node: "__start__", next: ["load_context"], at: AT },
      { id: "cp-4", step: 4, node: "route", next: ["specialist"], at: AT },
    ],
    feedback: { run_id: RUN_ID, rating: "up", tags: ["accurate"], comment: null, updated_at: AT },
    sandbox_of: null,
    version: 4,
    ...overrides,
  };
}

let detail: CopilotRunDetail;

function serve() {
  api.GET.mockImplementation((path: string, init: { params: { path: { run_id: string } } }) => {
    if (path === "/copilot/runs/{run_id}") {
      return init.params.path.run_id === detail.id ? answer(detail) : problem("not-found", 404);
    }
    return problem("not-found", 404);
  });
}

function renderInspector(id = RUN_ID) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RunInspector id={id} />
    </QueryClientProvider>,
  );
}

function runReads() {
  return api.GET.mock.calls.filter(([path]) => path === "/copilot/runs/{run_id}").length;
}

beforeEach(() => {
  api.GET.mockReset();
  api.POST.mockReset();
  router.push.mockReset();
  streams.length = 0;
  detail = leaveRunDetail();
  serve();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("the Run Inspector's header", () => {
  it("says how the run went, what it spent, and where its conversation is", async () => {
    renderInspector();
    const header = await screen.findByTestId("run-header");
    expect(within(header).getByTestId("run-message").textContent).toBe("“apply casual leave next Thu–Fri”");
    expect(within(header).getByTestId("run-status").textContent).toBe("Completed");
    expect(within(header).getByTestId("run-outcome").textContent).toBe("Carried out");
    expect(header.textContent).toContain("One specialist");
    expect(header.textContent).toContain("3 of 8 model calls");
    expect(header.textContent).toContain("2,360 of 6,000 tokens");
    expect(header.textContent).toContain("1.8 s");
    expect(header.textContent).toContain("Helpful");
    expect(within(header).getByRole("link", { name: "Open the conversation" }).getAttribute("href")).toBe(`/app/vera?thread=${THREAD_ID}`);
  });

  it("marks a replay and links the run it replays", async () => {
    detail = leaveRunDetail({ sandbox_of: "0193a7c2-0000-7000-8000-0000000a0009" });
    renderInspector();
    const header = await screen.findByTestId("run-header");
    expect(within(header).getByText("Replay")).toBeTruthy();
    expect(within(header).getByRole("link", { name: "an earlier run" }).getAttribute("href")).toBe("/app/vera/runs/0193a7c2-0000-7000-8000-0000000a0009");
  });

  it("says plainly when there is no such run, or none this person may see", async () => {
    renderInspector("0193a7c2-0000-7000-8000-0000000a0404");
    expect(await screen.findByRole("heading", { name: "There is no such run" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "All runs" }).getAttribute("href")).toBe("/app/vera/runs");
    // A run that cannot be read has no events to follow.
    expect(streams).toHaveLength(0);
  });
});

describe("the graph and the timeline, from the run's events", () => {
  it("reads the run's events from its stream and closes it once the run has ended", async () => {
    renderInspector();
    await screen.findByTestId("run-inspector");
    expect(streams[0]!.options.url).toBe(`/api/proxy/copilot/runs/${RUN_ID}/events`);
    const before = runReads();

    deliver(leaveRunDone().events);

    const steps = screen.getByRole("list", { name: "Steps of this run" });
    expect(within(steps).getByText("Route: done")).toBeTruthy();
    expect(within(steps).getByText("Execute: done")).toBeTruthy();
    expect(within(steps).getByText("Plan: skipped")).toBeTruthy();
    expect(screen.getByTestId("run-graph").dataset.outcome).toBe("executed");
    expect(streams[0]!.closed).toBe(true);
    // The run itself is read again for its final header, steps and actions.
    await waitFor(() => expect(runReads()).toBeGreaterThan(before));
  });

  it("keeps following a run that waits for approval, and ignores events delivered twice", async () => {
    detail = leaveRunDetail({ status: "waiting_approval", outcome: null });
    renderInspector();
    await screen.findByTestId("run-inspector");
    const waiting = leaveRunWaiting().events;
    deliver(waiting);
    deliver(waiting.slice(-3));

    expect(screen.getByText("Approval gate: waiting for approval")).toBeTruthy();
    expect(screen.getByTestId("events-state").dataset.state).toBe("live");
    expect(streams[0]!.closed).toBe(false);
    expect(screen.getByTestId("replay-controls").textContent).toContain(`All ${waiting.length} events`);
  });

  it("draws a bar per step on the timeline, with the wait for approval cut out", async () => {
    renderInspector();
    await screen.findByTestId("run-inspector");
    deliver(leaveRunDone().events);

    const timeline = screen.getByTestId("timeline");
    const table = within(timeline).getByRole("table");
    const rows = within(table)
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getByRole("rowheader").textContent);
    expect(rows).toContain("Route");
    expect(rows).toContain("Time specialist");
    expect(rows).toContain("Paused for approval");
    expect(screen.getByText(/Waited 1 min for approval/)).toBeTruthy();
  });
});

describe("a step in full", () => {
  it("shows each model call's prompt and version, model, tokens, latency and recording", async () => {
    renderInspector();
    await screen.findByTestId("run-inspector");
    const route = screen.getAllByTestId("step").find((step) => step.dataset.node === "route")!;
    fireEvent.click(within(route).getByText("Route"));

    const callInfo = within(route).getByTestId("model-call");
    expect(callInfo.dataset.prompt).toBe("copilot.route");
    expect(callInfo.textContent).toContain("copilot.route, version 3");
    expect(callInfo.textContent).toContain("llama-3.1-8b-instant");
    expect(callInfo.textContent).toContain("412");
    expect(callInfo.textContent).toContain("140 ms");
    expect(callInfo.textContent).toContain("Answered from a recording");
  });

  it("shows a tool's input from the events and its output as JSON, and the checks' verdicts", async () => {
    renderInspector();
    await screen.findByTestId("run-inspector");
    deliver(leaveRunDone().events);

    const tool = screen.getByTestId("tool-use");
    expect(tool.dataset.tool).toBe("leave_balance");
    const [input, output] = within(tool).getAllByRole("figure");
    expect(JSON.parse(input!.querySelector("pre")!.textContent!)).toEqual({ leave_type: "casual" });
    expect(JSON.parse(output!.querySelector("pre")!.textContent!)).toEqual({ ok: true, summary: "Casual leave: 8 days left" });
    expect(screen.getByTestId("verdicts").textContent).toContain("Every claim cited");
    expect(screen.getByTestId("run-action").textContent).toContain("LV-0061, waiting for Arjun Mehta");
  });
});

describe("replay", () => {
  it("re-applies the events to the graph one at a time, then shows the whole run again", async () => {
    renderInspector();
    await screen.findByTestId("run-inspector");
    const events = leaveRunDone().events;
    deliver(events);
    const controls = screen.getByTestId("replay-controls");

    vi.useFakeTimers();
    fireEvent.click(within(controls).getByRole("button", { name: "Replay" }));
    expect(controls.dataset.position).toBe("0");
    expect(controls.dataset.playing).toBe("true");
    expect(screen.getByTestId("agent-graph").dataset.phase).toBe("queued");

    // No pause is longer than a little over a second, so one each is enough.
    runTimers(events.length + 1, 1_300);
    expect(controls.dataset.position).toBe(String(events.length));
    expect(controls.dataset.playing).toBe("false");
    expect(screen.getByTestId("agent-graph").dataset.phase).toBe("completed");

    fireEvent.click(within(controls).getByRole("button", { name: "Show the whole run" }));
    expect(controls.dataset.position).toBe("all");
  });

  it("steps one event at a time, and plays faster at a higher speed", async () => {
    renderInspector();
    await screen.findByTestId("run-inspector");
    deliver(leaveRunDone().events);
    const controls = screen.getByTestId("replay-controls");

    fireEvent.click(within(controls).getByRole("button", { name: "Step" }));
    fireEvent.click(within(controls).getByRole("button", { name: "Step" }));
    expect(controls.dataset.position).toBe("2");
    expect(within(controls).getByRole("slider", { name: "Replay position" }).getAttribute("aria-valuetext")).toMatch(/^2 of \d+ events$/);

    vi.useFakeTimers();
    fireEvent.click(within(controls).getByLabelText("8×"));
    fireEvent.click(within(controls).getByRole("button", { name: "Play" }));
    // At 8×, no event waits longer than 150 ms.
    runTimers(6, 150);
    expect(controls.dataset.position).toBe("8");
  });
});

describe("checkpoints", () => {
  it("replays from a checkpoint as a new run, then opens it", async () => {
    api.POST.mockImplementation(() => answer({ id: "0193a7c2-0000-7000-8000-0000000a0002" }, 202));
    renderInspector();
    const list = await screen.findByTestId("checkpoints");
    const items = within(list).getAllByTestId("checkpoint");
    expect(items.map((item) => item.textContent)).toEqual([
      expect.stringContaining("At the start"),
      expect.stringContaining("After Route"),
    ]);
    expect(items[1]!.textContent).toContain("Next: Specialist");

    fireEvent.click(within(items[1]!).getByRole("button", { name: /Replay from here/ }));

    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/app/vera/runs/0193a7c2-0000-7000-8000-0000000a0002"));
    expect(api.POST).toHaveBeenCalledWith("/copilot/runs/{run_id}/replay", { params: { path: { run_id: RUN_ID } }, body: { checkpoint_id: "cp-4" } });
  });

  it("says why a replay did not start", async () => {
    api.POST.mockImplementation(() => problem("rate-limited", 429));
    renderInspector();
    const list = await screen.findByTestId("checkpoints");
    fireEvent.click(within(list).getAllByRole("button", { name: /Replay from here/ })[0]!);
    expect((await screen.findByRole("alert")).textContent).toContain("The replay did not start.");
    expect(router.push).not.toHaveBeenCalled();
  });
});

describe("reading the stream", () => {
  it("takes a well-formed event and leaves anything else", () => {
    const event = leaveRunDone().events[0]!;
    expect(parseRunEvent({ event: event.type, data: JSON.stringify(event), id: "1" })).toEqual(event);
    expect(parseRunEvent({ event: "message", data: JSON.stringify(event), id: "1" })).toBeNull();
    expect(parseRunEvent({ event: event.type, data: "{not json", id: "1" })).toBeNull();
    expect(parseRunEvent({ event: event.type, data: JSON.stringify({ ...event, seq: 0 }), id: "1" })).toBeNull();
  });
});
