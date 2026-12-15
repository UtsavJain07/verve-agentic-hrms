import { act, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { reconnectRun, runView, useRunView, watchRun } from "@/lib/copilot/run-sessions";

import { RUN_ID, fakeRunStreams, interrupted, leaveExecutedLog, leaveProposalLog, onCallLog, resetSeq, started } from "../../support/copilot";

let streams: ReturnType<typeof fakeRunStreams>;

beforeEach(() => {
  streams = fakeRunStreams();
});

function Status({ runId }: { runId: string | null }) {
  const { turn, stream } = useRunView(runId);
  return (
    <p data-testid="status">
      {turn.status} {turn.lastSeq} {stream}
    </p>
  );
}

describe("one live view per run, shared by its readers", () => {
  it("opens one stream for every reader of a run, and closes it when the last one leaves", () => {
    const stopA = watchRun(RUN_ID, () => {});
    const stopB = watchRun(RUN_ID, () => {});
    expect(streams.streams).toHaveLength(1);
    stopA();
    expect(streams.of(RUN_ID).closed).toBe(false);
    stopB();
    expect(streams.of(RUN_ID).closed).toBe(true);
  });

  it("folds the events into the turn, and a reader that comes back resumes after the last one it had", () => {
    const stop = watchRun(RUN_ID, () => {});
    const log = leaveProposalLog();
    streams.of(RUN_ID).emit(...log);
    expect(runView(RUN_ID).turn.status).toBe("waiting_approval");
    stop();

    watchRun(RUN_ID, () => {});
    expect(streams.streams).toHaveLength(2);
    expect(streams.of(RUN_ID).after).toBe(log.length);
  });

  it("does not open a stream again for a run that has ended", () => {
    const stop = watchRun(RUN_ID, () => {});
    streams.of(RUN_ID).emit(...onCallLog());
    streams.of(RUN_ID).setState("closed");
    stop();
    watchRun(RUN_ID, () => {});
    expect(streams.streams).toHaveLength(1);
    expect(runView(RUN_ID).turn.status).toBe("completed");
  });

  it("reads on after an interrupted run is resumed", () => {
    watchRun(RUN_ID, () => {});
    resetSeq();
    streams.of(RUN_ID).emit(started(), interrupted());
    streams.of(RUN_ID).setState("closed");
    reconnectRun(RUN_ID);
    expect(streams.streams).toHaveLength(2);
    expect(streams.of(RUN_ID).after).toBe(2);
    resetSeq(2);
    streams.of(RUN_ID).emit(started(true));
    expect(runView(RUN_ID).turn).toMatchObject({ status: "running", resumed: true });
  });

  it("marks a run the API does not have", () => {
    watchRun(RUN_ID, () => {});
    act(() => streams.of(RUN_ID).options.onMissing?.());
    expect(runView(RUN_ID).missing).toBe(true);
  });

  it("keeps a component up to date with the run, and shows nothing for no run", () => {
    const { rerender } = render(<Status runId={null} />);
    expect(screen.getByTestId("status").textContent).toBe("pending 0 closed");
    rerender(<Status runId={RUN_ID} />);
    expect(screen.getByTestId("status").textContent).toBe("pending 0 open");
    act(() => streams.of(RUN_ID).emit(...leaveProposalLog(), ...leaveExecutedLog()));
    expect(screen.getByTestId("status").textContent).toBe("completed 13 open");
    act(() => streams.of(RUN_ID).setState("closed"));
    expect(screen.getByTestId("status").textContent).toBe("completed 13 closed");
  });
});
