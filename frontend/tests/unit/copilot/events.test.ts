import { describe, expect, it } from "vitest";

import { isTerminalEvent, parseRunEvent } from "@/lib/copilot/events";

import { completed, interrupted, leaveCard, leaveProposalLog, onCallLog, resetSeq } from "../../support/copilot";

function message(data: unknown, event = "message", id: string | null = null) {
  return { event, data: JSON.stringify(data), id };
}

describe("reading a run's events", () => {
  it("reads every event of the fixture logs as it was sent", () => {
    for (const event of [...leaveProposalLog(), ...onCallLog()]) {
      expect(parseRunEvent(message(event, event.type, String(event.seq)))).toEqual(event);
    }
  });

  it("takes the type from the data when the frame names none", () => {
    resetSeq();
    const event = completed("answered");
    expect(parseRunEvent(message(event))?.type).toBe("run.completed");
  });

  it("ignores a frame whose name and data disagree, an unknown type, and data that does not fit", () => {
    resetSeq();
    const event = completed("answered");
    expect(parseRunEvent(message(event, "run.failed"))).toBeNull();
    expect(parseRunEvent(message({ type: "run.teleported", seq: 1, ts: "2026-10-22T04:30:00Z" }))).toBeNull();
    expect(parseRunEvent(message({ type: "run.queued", seq: 0, ts: "2026-10-22T04:30:00Z", position: 1, wait_seconds: 0 }))).toBeNull();
    expect(parseRunEvent({ event: "message", data: "{not json", id: null })).toBeNull();
  });

  it("fills the API's defaults: an interruption is resumable, a card without arguments has none", () => {
    resetSeq();
    const withoutResumable: Partial<ReturnType<typeof interrupted>> = interrupted();
    delete withoutResumable.resumable;
    expect(parseRunEvent(message(withoutResumable))).toMatchObject({ type: "run.interrupted", resumable: true });
    const cardWithoutArgs: Partial<ReturnType<typeof leaveCard>> = leaveCard();
    delete cardWithoutArgs.args;
    const parsed = parseRunEvent(message({ type: "approval.required", seq: 3, ts: "2026-10-22T04:30:00Z", actions: [cardWithoutArgs] }));
    expect(parsed?.type === "approval.required" && parsed.actions[0]?.args).toEqual({});
  });

  it("knows the four events that end a stream", () => {
    resetSeq();
    expect(isTerminalEvent(completed())).toBe(true);
    expect(isTerminalEvent(interrupted())).toBe(true);
    expect(leaveProposalLog().some(isTerminalEvent)).toBe(false);
  });
});
