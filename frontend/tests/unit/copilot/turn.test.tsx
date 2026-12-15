import { QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LiveTurn, PendingTurn, StoredTurn } from "@/components/copilot/turn";
import type { RunEvent } from "@/lib/copilot/events";
import { foldEvents, type TurnStatus } from "@/lib/copilot/reducer";
import { useRunView, type RunView } from "@/lib/copilot/run-sessions";
import type { StreamState } from "@/lib/notifications/resumable-event-source";

import {
  LEAVE_QUESTION,
  RUN_ID,
  completed,
  degraded,
  delta,
  failed,
  fakeRunStreams,
  interrupted,
  json,
  queued,
  resetSeq,
  run,
  started,
  toolCalled,
} from "../../support/copilot";
import { fakeApi, testQueryClient, type FakeApi } from "../../support/talent";

vi.mock("motion/react", () => import("../../support/motion"));
const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));
vi.mock("@/components/copilot/mini-graph-slot", () => ({ MiniGraphSlot: () => <div data-testid="mini-graph-slot" /> }));

let api: FakeApi;
let streams: ReturnType<typeof fakeRunStreams>;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
  streams = fakeRunStreams();
});

function viewOf(events: RunEvent[], stream: StreamState = "open", missing = false): RunView {
  return { turn: foldEvents(events), stream, missing };
}

function renderTurn(view: RunView, status: TurnStatus = view.turn.status) {
  render(
    <QueryClientProvider client={testQueryClient()}>
      <LiveTurn runId={RUN_ID} question={LEAVE_QUESTION} status={status} view={view} fresh={false} />
    </QueryClientProvider>,
  );
}

function Live() {
  const view = useRunView(RUN_ID);
  return <LiveTurn runId={RUN_ID} question={LEAVE_QUESTION} status={view.turn.status} view={view} fresh={false} />;
}

describe("the live turn", () => {
  it("says where the run is in the queue, then that Vera is working, with the tools it calls", () => {
    resetSeq();
    renderTurn(viewOf([queued(2, 20)]));
    expect(screen.getByTestId("queue-notice").textContent).toBe("You are number 2 in line; about 20 seconds.");
    expect(screen.getByTestId("vera-reply").getAttribute("aria-busy")).toBe("true");
  });

  it("shows Vera at work before the first sentence, and the reconnecting banner while the stream retries", () => {
    resetSeq();
    renderTurn(viewOf([started(), toolCalled("who_is_out", {})], "waiting"));
    expect(screen.getByText("Vera is working on it…")).toBeTruthy();
    expect(screen.getByTestId("tool-chip").dataset.callState).toBe("running");
    expect(screen.getByTestId("reconnecting-banner")).toBeTruthy();
    expect(screen.queryByTestId("queue-notice")).toBeNull();
  });

  it("says what went wrong when the run failed, and that nothing changed", () => {
    resetSeq();
    renderTurn(viewOf([started(), failed("The model gave up.")]));
    expect(screen.getByTestId("vera-failed").textContent).toBe("The model gave up. Nothing was changed.");
    expect(screen.getByRole("link", { name: "Inspect this run" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Did Vera help?" })).toBeNull();
  });

  it("shows the paused card when no model could be reached", () => {
    resetSeq();
    renderTurn(viewOf([started(), degraded(), completed("degraded", [{ kind: "degraded", text: "Vera answered without a model." }])]));
    expect(screen.getByRole("region", { name: "AI paused" })).toBeTruthy();
    expect(screen.getByRole("list", { name: "About this answer" }).textContent).toBe("Vera answered without a model.");
  });

  it("says when the run is not there any more", () => {
    renderTurn(viewOf([], "closed", true), "completed");
    expect(screen.getByTestId("vera-missing").textContent).toBe("This answer is no longer available.");
  });

  it("resumes an interrupted run and reads on from where it stopped", async () => {
    api.on("POST", new RegExp(`^/copilot/runs/${RUN_ID}/resume$`), () => json(run({ status: "queued" })));
    render(
      <QueryClientProvider client={testQueryClient()}>
        <Live />
      </QueryClientProvider>,
    );
    resetSeq();
    act(() => streams.of(RUN_ID).emit(started(), delta(0, "Half an answer."), interrupted()));
    act(() => streams.of(RUN_ID).setState("closed"));
    fireEvent.click(screen.getByRole("button", { name: "Resume" }));
    await waitFor(() => expect(streams.streams).toHaveLength(2));
    expect(streams.of(RUN_ID).after).toBe(3);
    resetSeq(3);
    act(() => streams.of(RUN_ID).emit(started(true), delta(1, "And the rest."), completed()));
    expect(screen.getByTestId("vera-answer").textContent).toBe("Half an answer. And the rest.");
    expect(screen.queryByTestId("interrupted-card")).toBeNull();
  });
});

describe("the other turns", () => {
  it("shows an earlier turn's kept reply without its markers, and how it ended", () => {
    render(<StoredTurn runId={RUN_ID} question={LEAVE_QUESTION} answer="Done: **LV-0042** [1]." status="completed" outcome="executed" />);
    expect(screen.getByRole("article", { name: LEAVE_QUESTION }).textContent).toContain("Done: LV-0042.");
    expect(screen.getByText("LV-0042").tagName).toBe("STRONG");
    expect(screen.getByText("Done")).toBeTruthy();
  });

  it("says when no reply was kept, and that a stopped run was stopped", () => {
    render(<StoredTurn runId={RUN_ID} question={LEAVE_QUESTION} answer={null} status="cancelled" outcome={null} />);
    expect(screen.getByTestId("vera-no-reply")).toBeTruthy();
    expect(screen.getByText("Stopped")).toBeTruthy();
  });

  it("shows a question on its way", () => {
    render(<PendingTurn question={LEAVE_QUESTION} />);
    expect(screen.getByRole("heading", { name: LEAVE_QUESTION })).toBeTruthy();
    expect(screen.getByText("Sending…")).toBeTruthy();
  });
});
