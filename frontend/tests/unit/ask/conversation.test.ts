import { describe, expect, it } from "vitest";

import {
  ABSTENTION_FALLBACK,
  announcementOf,
  conversationReducer,
  historyOf,
  isKeywordOnly,
  isModelless,
  isUnranked,
  withheldCount,
  withheldNote,
  type Turn,
} from "@/components/knowledge/ask/conversation";
import type { AskEvent } from "@/lib/knowledge/ask-events";

import { ABSTENTION, abstainedStream, answeredStream, citationEvent, completedEvent, deltaEvent, resetSeq, retrievalEvent, withheldEvent } from "../../support/ask";

/** The conversation after asking `question` and receiving `events`. */
function turnAfter(events: readonly AskEvent[], finished: "completed" | "stopped" | "interrupted" | null = "completed", question = "Sick leave?"): Turn {
  let turns = conversationReducer([], { type: "asked", id: "turn-1", question });
  for (const event of events) {
    turns = conversationReducer(turns, { type: "event", id: "turn-1", event });
  }
  if (finished !== null) {
    turns = conversationReducer(turns, { type: "finished", id: "turn-1", outcome: { kind: finished } });
  }
  const [turn] = turns;
  if (!turn) {
    throw new Error("no turn");
  }
  return turn;
}

describe("conversationReducer", () => {
  it("keeps turns newest first, each streaming until it finishes", () => {
    let turns = conversationReducer([], { type: "asked", id: "turn-1", question: "First?" });
    turns = conversationReducer(turns, { type: "asked", id: "turn-2", question: "Second?" });
    expect(turns.map((turn) => [turn.id, turn.status])).toEqual([
      ["turn-2", "streaming"],
      ["turn-1", "streaming"],
    ]);
  });

  it("folds the events into the turn: retrieval, sources in number order, sentences and the end", () => {
    resetSeq();
    const events = [retrievalEvent(), citationEvent(2), citationEvent(1), deltaEvent(0, "One [1]."), deltaEvent(0, "One [1]."), withheldEvent(1), withheldEvent(1), completedEvent({ withheld: 1 })];
    const turn = turnAfter(events, null);
    expect(turn.status).toBe("completed");
    expect(turn.sources.map((source) => source.n)).toEqual([1, 2]);
    expect(turn.sentences).toHaveLength(1);
    expect(turn.withheld).toHaveLength(1);
    expect(turn.completed?.answer_id).toBeTruthy();
  });

  it("marks a turn stopped, or failed with the reason, when it ends without the last event", () => {
    resetSeq();
    expect(turnAfter([retrievalEvent()], "stopped").status).toBe("stopped");
    const failed = turnAfter([retrievalEvent()], "interrupted");
    expect(failed.status).toBe("failed");
    expect(failed.failure?.title).toBe("The answer stopped arriving");
  });

  it("keeps a turn complete when the connection breaks after its last event", () => {
    expect(turnAfter(answeredStream(), "interrupted").status).toBe("completed");
  });

  it("words a refusal from the API's problem", () => {
    let turns = conversationReducer([], { type: "asked", id: "turn-1", question: "Hi?" });
    turns = conversationReducer(turns, {
      type: "finished",
      id: "turn-1",
      outcome: { kind: "refused", problem: { type: "urn:verve:problem:rate-limited", title: "Too many requests", status: 429, detail: "" }, retryAfterSeconds: 60 },
    });
    expect(turns[0]?.failure).toEqual({ title: "Too many requests", detail: "You have asked a lot of questions in a short time. You can ask again in 60 seconds." });
  });
});

describe("what a turn says about itself", () => {
  it("tells keyword-only and unranked searches apart", () => {
    resetSeq();
    const keyword = turnAfter([retrievalEvent({ mode: "keyword_reranked", degraded: ["embeddings_unavailable"] })], null);
    expect(isKeywordOnly(keyword)).toBe(true);
    expect(isUnranked(keyword)).toBe(false);
    resetSeq();
    const fused = turnAfter([retrievalEvent({ mode: "hybrid_fused", degraded: ["reranker_unavailable"] })], null);
    expect(isKeywordOnly(fused)).toBe(false);
    expect(isUnranked(fused)).toBe(true);
    resetSeq();
    const both = turnAfter([retrievalEvent({ mode: "keyword_only", degraded: ["embeddings_unavailable", "reranker_unavailable"] })], null);
    expect([isKeywordOnly(both), isUnranked(both)]).toEqual([true, true]);
  });

  it("knows when no model could write the answer", () => {
    resetSeq();
    const turn = turnAfter([retrievalEvent(), citationEvent(1), completedEvent({ degraded: ["quota_exhausted"], message: "Vera can't write an answer right now." })]);
    expect(isModelless(turn)).toBe(true);
    expect(isModelless(turnAfter(answeredStream()))).toBe(false);
  });

  it("counts withheld sentences and says so in one sentence", () => {
    resetSeq();
    const turn = turnAfter([retrievalEvent(), withheldEvent(0), completedEvent({ withheld: 2 })]);
    expect(withheldCount(turn)).toBe(2);
    expect(withheldNote(0)).toBeNull();
    expect(withheldNote(1)).toBe("One sentence was withheld because the sources did not support it.");
    expect(withheldNote(2)).toBe("2 sentences were withheld because the sources did not support them.");
  });

  it("sends back only finished turns as history, oldest first", () => {
    let turns = conversationReducer([], { type: "asked", id: "turn-1", question: "First?" });
    for (const event of answeredStream()) {
      turns = conversationReducer(turns, { type: "event", id: "turn-1", event });
    }
    turns = conversationReducer(turns, { type: "asked", id: "turn-2", question: "Second?" });
    expect(historyOf(turns)).toEqual([{ question: "First?", answer: "Unused sick leave does not carry forward. It lapses at the end of the leave year." }]);
  });
});

describe("announcementOf", () => {
  it("says nothing while the answer arrives", () => {
    resetSeq();
    expect(announcementOf(turnAfter([retrievalEvent(), citationEvent(1), deltaEvent(0, "One [1].")], null))).toBe("");
    expect(announcementOf(undefined)).toBe("");
  });

  it("reads the whole answer once, without markers, with its number of sources", () => {
    expect(announcementOf(turnAfter(answeredStream()))).toBe(
      "Unused sick leave does not carry forward. It lapses at the end of the leave year. Answer complete, with 1 source.",
    );
  });

  it("reads the abstention as the API words it", () => {
    expect(announcementOf(turnAfter(abstainedStream()))).toBe(ABSTENTION);
    resetSeq();
    expect(announcementOf(turnAfter([completedEvent({ abstained: true, message: null })]))).toBe(ABSTENTION_FALLBACK);
  });

  it("says when an answer was stopped or failed", () => {
    resetSeq();
    expect(announcementOf(turnAfter([retrievalEvent()], "stopped"))).toBe("The answer was stopped.");
    resetSeq();
    expect(announcementOf(turnAfter([retrievalEvent()], "interrupted"))).toContain("The answer stopped arriving.");
  });
});
