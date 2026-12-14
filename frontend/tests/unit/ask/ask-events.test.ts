import { describe, expect, it } from "vitest";

import { parseAskEvent } from "@/lib/knowledge/ask-events";
import type { SseMessage } from "@/lib/notifications/sse-parser";

import { citationEvent, completedEvent, deltaEvent, resetSeq, retrievalEvent, withheldEvent } from "../../support/ask";

function message(event: string, data: unknown): SseMessage {
  return { event, data: typeof data === "string" ? data : JSON.stringify(data), id: "1" };
}

describe("parseAskEvent", () => {
  it("reads every kind of event the answer stream sends", () => {
    resetSeq();
    const events = [retrievalEvent({ rewritten: "Can I carry sick leave into next year?" }), citationEvent(1), deltaEvent(0, "It lapses [1]."), withheldEvent(1), completedEvent()];
    for (const event of events) {
      expect(parseAskEvent(message(event.type, event))).toEqual(event);
    }
  });

  it("reads a message without an event name by the type its data gives", () => {
    resetSeq();
    const event = completedEvent({ abstained: true, abstain_reason: "no_results", message: "Not covered." });
    expect(parseAskEvent(message("message", event))).toEqual(event);
  });

  it("keeps a highlight that is null and a page that is a number", () => {
    resetSeq();
    const event = deltaEvent(0, "Sentence [2].", [{ n: 2, quote: "Quoted.", highlight: null }]);
    expect(parseAskEvent(message("answer.delta", event))).toEqual(event);
    const source = citationEvent(2, { page: 3 });
    expect(parseAskEvent(message("citation", source))).toMatchObject({ page: 3 });
  });

  it("ignores an event of a type it does not know", () => {
    expect(parseAskEvent(message("answer.thinking", { type: "answer.thinking", seq: 1, ts: "2026-12-10T04:30:00Z" }))).toBeNull();
  });

  it("ignores an event whose name and data disagree", () => {
    resetSeq();
    expect(parseAskEvent(message("citation", retrievalEvent()))).toBeNull();
  });

  it("ignores data that is not JSON, or JSON of the wrong shape", () => {
    expect(parseAskEvent(message("retrieval", "{not json"))).toBeNull();
    resetSeq();
    expect(parseAskEvent(message("retrieval", { ...retrievalEvent(), mode: "psychic" }))).toBeNull();
    resetSeq();
    expect(parseAskEvent(message("answer.withheld", { ...withheldEvent(0), reason: "too_long" }))).toBeNull();
    resetSeq();
    const withoutId: Partial<ReturnType<typeof completedEvent>> = completedEvent();
    delete withoutId.answer_id;
    expect(parseAskEvent(message("answer.completed", withoutId))).toBeNull();
  });
});
