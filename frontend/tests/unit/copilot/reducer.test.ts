import { describe, expect, it } from "vitest";

import { emptyTurn, foldEvents, isFinished, isOpen, reduceTurn } from "@/lib/copilot/reducer";

import {
  ACTION_ID,
  approvalRequired,
  cancelled,
  degraded,
  failed,
  interrupted,
  leaveCard,
  leaveExecutedLog,
  leaveProposalLog,
  nodeStarted,
  onCallLog,
  queued,
  resetSeq,
  started,
} from "../../support/copilot";

describe("folding a run's events into its turn", () => {
  it("builds the leave proposal: queue, tools settled, the sentence and the waiting card", () => {
    const log = leaveProposalLog();
    const queuedOnly = foldEvents(log.slice(0, 1));
    expect(queuedOnly.status).toBe("queued");
    expect(queuedOnly.queue).toEqual({ position: 2, waitSeconds: 20 });

    const turn = foldEvents(log);
    expect(turn.status).toBe("waiting_approval");
    expect(turn.queue).toBeNull();
    expect(turn.route?.intent).toBe("request_leave");
    expect(turn.tools.map((call) => [call.tool, call.state, call.summary])).toEqual([
      ["get_leave_balances", "ok", "8 days of casual leave left"],
      ["request_leave", "ok", "Proposed casual leave for 2 days"],
    ]);
    expect(turn.sentences.map((sentence) => sentence.text)).toEqual(["Here is the request for you to check."]);
    expect(turn.actions.map((card) => card.id)).toEqual([ACTION_ID]);
    expect(turn.approvalSeq).toBe(9);
    expect(turn.lastSeq).toBe(9);
    expect(turn.events).toHaveLength(9);
  });

  it("ignores an event at or below the last one seen, so a reconnect that sends it again changes nothing", () => {
    const log = leaveProposalLog();
    const once = foldEvents(log);
    expect(foldEvents(log, once)).toBe(once);
    expect(reduceTurn(once, log[3]!)).toBe(once);
  });

  it("rebuilds the same turn after a reload, whether the events came in one go or in pieces", () => {
    const log = [...leaveProposalLog(), ...leaveExecutedLog()];
    const inPieces = foldEvents(log.slice(5), foldEvents(log.slice(0, 5)));
    const withRepeats = foldEvents([...log.slice(0, 7), ...log.slice(3)]);
    expect(inPieces).toEqual(foldEvents(log));
    expect(withRepeats).toEqual(foldEvents(log));
  });

  it("carries the approval through: resumed, executed, the confirmation and the outcome", () => {
    const turn = foldEvents([...leaveProposalLog(), ...leaveExecutedLog()]);
    expect(turn.status).toBe("completed");
    expect(turn.outcome).toBe("executed");
    expect(turn.resumed).toBe(true);
    expect(turn.executed[ACTION_ID]).toMatchObject({ ok: true, code: "LV-0042" });
    expect(turn.sentences).toHaveLength(2);
    expect(turn.usage?.calls).toBe(3);
  });

  it("replaces a card sent again with a changed preview, keeping one card per action", () => {
    const log = leaveProposalLog();
    resetSeq(9);
    const resent = approvalRequired([leaveCard({ preview_sha256: "c".repeat(64), summary: "Casual leave, Thu 29 Oct 2026, 1 day" })]);
    const turn = foldEvents([...log, resent]);
    expect(turn.actions).toHaveLength(1);
    expect(turn.actions[0]?.summary).toBe("Casual leave, Thu 29 Oct 2026, 1 day");
    expect(turn.approvalSeq).toBe(10);
  });

  it("keeps the sources by number and the sentences by index, whatever order they arrive in", () => {
    const log = onCallLog();
    const turn = foldEvents(log);
    expect(turn.sources.map((source) => source.n)).toEqual([1, 2]);
    expect(turn.sentences.map((sentence) => sentence.index)).toEqual([0, 1]);
    expect(turn.status).toBe("completed");
  });

  it("ends as failed, cancelled or interrupted, with what the API said", () => {
    resetSeq();
    expect(foldEvents([started(), failed("The model gave up.")]).failure).toEqual({ code: "internal", message: "The model gave up." });
    resetSeq();
    expect(foldEvents([queued(), cancelled()]).status).toBe("cancelled");
    resetSeq();
    const cut = foldEvents([started(), interrupted()]);
    expect(cut.status).toBe("interrupted");
    resetSeq(2);
    expect(foldEvents([started(true)], cut)).toMatchObject({ status: "running", resumed: true });
  });

  it("notes a paused Vera with the links to do it by hand", () => {
    resetSeq();
    expect(foldEvents([started(), degraded()]).degraded).toEqual({ reason: "quota", links: [{ label: "Apply for leave", href: "/app/leave" }] });
  });

  it("counts a step as proof the run is running, for a stream read from the middle", () => {
    resetSeq(4);
    expect(reduceTurn(emptyTurn(), nodeStarted("plan")).status).toBe("running");
  });

  it("tells open runs from finished ones", () => {
    expect(["pending", "queued", "running", "waiting_approval"].every((status) => isOpen(status as never))).toBe(true);
    expect(["completed", "failed", "cancelled", "interrupted"].every((status) => isFinished(status as never) && !isOpen(status as never))).toBe(true);
  });
});
