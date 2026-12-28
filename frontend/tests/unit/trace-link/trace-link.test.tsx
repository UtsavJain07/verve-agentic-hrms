import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RunInspector } from "@/components/copilot/inspector/run-inspector";
import { TraceLink, traceLinkOf } from "@/components/copilot/inspector/trace-link";
import type { CopilotRunDetail } from "@/lib/api/types";

import { RUN_ID } from "../copilot-graph/run-logs";

const TRACE = "4bf92f3577b34da6a3ce929d0e0e4736";
const TRACE_URL = `https://langfuse.example.com/project/demo-project/traces/${TRACE}`;
const NAME = "Open this run's trace in Langfuse, opens in a new tab";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
/* The run's event stream stays shut: the header is what is tested here. */
vi.mock("@/lib/notifications/resumable-event-source", () => ({
  ResumableEventSource: class {
    start() {}
    close() {}
  },
}));

function answer(data: unknown) {
  return Promise.resolve({ data, error: undefined, response: { ok: true, status: 200 } });
}

const AT = "2026-10-26T05:30:00Z";

function runDetail(traceUrl: string | null | undefined): CopilotRunDetail {
  return {
    id: RUN_ID,
    thread_id: "0193a7c2-0000-7000-8000-0000000b0001",
    message: "how many casual leave days do I have",
    status: "completed",
    outcome: "answered",
    route: null,
    queued_at: AT,
    started_at: AT,
    ended_at: "2026-10-26T05:30:04Z",
    position: null,
    usage: { calls: 1, tokens_in: 800, tokens_out: 60, active_ms: 900, budget_calls: 8, budget_tokens: 6000 },
    actions: [],
    steps: [],
    checkpoints: [],
    feedback: null,
    sandbox_of: null,
    version: 2,
    ...(traceUrl === undefined ? {} : { trace_url: traceUrl }),
  };
}

async function renderInspector(traceUrl: string | null | undefined) {
  api.GET.mockImplementation(() => answer(runDetail(traceUrl)));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RunInspector id={RUN_ID} />
    </QueryClientProvider>,
  );
  return screen.findByTestId("run-header");
}

beforeEach(() => {
  api.GET.mockReset();
});

describe("where a run's trace is", () => {
  it("takes the trace id from the end of the address", () => {
    expect(traceLinkOf(TRACE_URL)).toEqual({ href: TRACE_URL, traceId: TRACE });
    expect(traceLinkOf(`http://localhost:4318/project/e2e-project/traces/${TRACE}`)?.traceId).toBe(TRACE);
  });

  it("keeps the link but no id when the address ends in something else", () => {
    expect(traceLinkOf("https://langfuse.example.com/project/demo-project/traces/not-an-id")).toEqual({
      href: "https://langfuse.example.com/project/demo-project/traces/not-an-id",
      traceId: null,
    });
  });

  it("is nothing without an address, or with one that is not a web address", () => {
    expect(traceLinkOf(null)).toBeNull();
    expect(traceLinkOf(undefined)).toBeNull();
    expect(traceLinkOf("")).toBeNull();
    expect(traceLinkOf("javascript:alert(1)")).toBeNull();
    expect(traceLinkOf("/project/demo-project/traces/x")).toBeNull();
  });
});

describe("the trace link", () => {
  it("opens the trace in a new tab, safely, and names that in its accessible name", () => {
    render(<TraceLink traceUrl={TRACE_URL} />);
    const link = screen.getByRole("link", { name: NAME });
    expect(link.textContent).toBe("Open in Langfuse");
    expect(link.getAttribute("href")).toBe(TRACE_URL);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("shows the trace id in the monospaced face, with Copy that says Copied", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    render(<TraceLink traceUrl={TRACE_URL} />);
    const id = screen.getByTestId("trace-id");
    expect(id.textContent).toBe(`Trace ${TRACE}`);
    expect(id.className).toContain("font-mono");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Copy the trace id" }));
    });
    expect(writeText).toHaveBeenCalledWith(TRACE);
    expect(screen.getByRole("status").textContent).toBe("Copied");
  });

  it("renders nothing at all without an address", () => {
    const { container } = render(<TraceLink traceUrl={null} />);
    expect(container.innerHTML).toBe("");
  });
});

describe("the Run Inspector's header", () => {
  it("links the run's trace when the API gives its address", async () => {
    const header = await renderInspector(TRACE_URL);
    expect(within(header).getByRole("link", { name: NAME }).getAttribute("href")).toBe(TRACE_URL);
    expect(within(header).getByTestId("trace-id").textContent).toContain(TRACE);
  });

  it("has no trace link when the address is null or left out", async () => {
    const header = await renderInspector(null);
    expect(within(header).queryByTestId("trace-link")).toBeNull();
    expect(within(header).getByRole("link", { name: "Open the conversation" })).toBeTruthy();
  });

  it("has no trace link when the API leaves the field out", async () => {
    const header = await renderInspector(undefined);
    expect(within(header).queryByRole("link", { name: NAME })).toBeNull();
  });
});
