import type { AnswerCompletedEvent, AnswerDeltaEvent, AnswerWithheldEvent, AskEvent, CitationEvent, Degradation, RetrievalEvent } from "@/lib/knowledge/ask-events";
import { historyFrom, INTERRUPTED_MESSAGE, OFFLINE_MESSAGE, refusalMessage, withoutMarkers, type AskOutcome, type AskTurn } from "@/lib/knowledge/ask";
import type { ProblemMessage } from "@/lib/problem-messages";

/*
 * A conversation with the policies, as a list of turns: each question and
 * what has arrived of its answer. Events are folded in as they come, so the
 * page shows the answer one released sentence at a time.
 */

export type TurnStatus = "streaming" | "completed" | "stopped" | "failed";

export interface Turn {
  /** This page's own id for the turn. */
  id: string;
  question: string;
  status: TurnStatus;
  retrieval: RetrievalEvent | null;
  /** The numbered sources, in number order. */
  sources: CitationEvent[];
  /** The released sentences, in order. */
  sentences: AnswerDeltaEvent[];
  withheld: AnswerWithheldEvent[];
  completed: AnswerCompletedEvent | null;
  /** Why the answer failed, when it did. */
  failure: ProblemMessage | null;
}

export type ConversationAction =
  | { type: "asked"; id: string; question: string }
  | { type: "event"; id: string; event: AskEvent }
  | { type: "finished"; id: string; outcome: AskOutcome };

function newTurn(id: string, question: string): Turn {
  return { id, question, status: "streaming", retrieval: null, sources: [], sentences: [], withheld: [], completed: null, failure: null };
}

/** Each source once, by its number: a repeated number replaces the earlier one. */
function withSource(sources: readonly CitationEvent[], source: CitationEvent): CitationEvent[] {
  return [...sources.filter((existing) => existing.n !== source.n), source].sort((a, b) => a.n - b.n);
}

function withEvent(turn: Turn, event: AskEvent): Turn {
  switch (event.type) {
    case "retrieval":
      return { ...turn, retrieval: event };
    case "citation":
      return { ...turn, sources: withSource(turn.sources, event) };
    case "answer.delta":
      // A sentence arrives once; a repeat of its index changes nothing.
      return turn.sentences.some((sentence) => sentence.index === event.index) ? turn : { ...turn, sentences: [...turn.sentences, event] };
    case "answer.withheld":
      return turn.withheld.some((withheld) => withheld.index === event.index) ? turn : { ...turn, withheld: [...turn.withheld, event] };
    case "answer.completed":
      return { ...turn, completed: event, status: "completed" };
  }
}

function failureOf(outcome: AskOutcome): ProblemMessage | null {
  switch (outcome.kind) {
    case "refused":
      return refusalMessage(outcome.problem, outcome.retryAfterSeconds);
    case "offline":
      return OFFLINE_MESSAGE;
    case "interrupted":
    case "signed-out":
      return INTERRUPTED_MESSAGE;
    case "completed":
    case "stopped":
      return null;
  }
}

function finished(turn: Turn, outcome: AskOutcome): Turn {
  if (turn.completed !== null) {
    return { ...turn, status: "completed" };
  }
  if (outcome.kind === "stopped") {
    return { ...turn, status: "stopped" };
  }
  return { ...turn, status: "failed", failure: failureOf(outcome) };
}

/** The conversation after `action`. Turns are kept newest first. */
export function conversationReducer(turns: readonly Turn[], action: ConversationAction): Turn[] {
  if (action.type === "asked") {
    return [newTurn(action.id, action.question), ...turns];
  }
  return turns.map((turn) => {
    if (turn.id !== action.id) {
      return turn;
    }
    return action.type === "event" ? withEvent(turn, action.event) : finished(turn, action.outcome);
  });
}

/** The history the next question is sent with: the last finished turns, oldest first. */
export function historyOf(turns: readonly Turn[]): AskTurn[] {
  const finishedTurns = turns.filter((turn) => turn.status === "completed").reverse();
  return historyFrom(
    finishedTurns.map((turn) => ({
      question: turn.question,
      sentences: turn.sentences.map((sentence) => sentence.text),
      message: turn.completed?.message ?? null,
    })),
  );
}

/* What the page says about a turn, worked out from its events. */

/** Everything that did not work as usual, from the retrieval event and the last one. */
export function degradationsOf(turn: Turn): Set<Degradation> {
  return new Set([...(turn.retrieval?.degraded ?? []), ...(turn.completed?.degraded ?? [])]);
}

/** Only the words matched: the search by meaning was unavailable. */
export function isKeywordOnly(turn: Turn): boolean {
  const mode = turn.completed?.retrieval_mode ?? turn.retrieval?.mode;
  return degradationsOf(turn).has("embeddings_unavailable") || mode === "keyword_only" || mode === "keyword_reranked";
}

/** The passages kept the order both searches agreed on: the reranker was unavailable. */
export function isUnranked(turn: Turn): boolean {
  const mode = turn.completed?.retrieval_mode ?? turn.retrieval?.mode;
  const degraded = degradationsOf(turn);
  return degraded.has("reranker_unavailable") || degraded.has("grounding_lexical") || mode === "hybrid_fused" || mode === "keyword_only";
}

/** No model could write the answer (unavailable, out of quota or over budget): the passages stand in for it. */
export function isModelless(turn: Turn): boolean {
  const degraded = degradationsOf(turn);
  return degraded.has("llm_unavailable") || degraded.has("quota_exhausted") || degraded.has("budget_exceeded");
}

/** How many sentences were held back for failing their checks. */
export function withheldCount(turn: Turn): number {
  return Math.max(turn.withheld.length, turn.completed?.withheld ?? 0);
}

/** "One sentence was withheld because ...", or null when none was. */
export function withheldNote(count: number): string | null {
  if (count <= 0) {
    return null;
  }
  return count === 1
    ? "One sentence was withheld because the sources did not support it."
    : `${count} sentences were withheld because the sources did not support them.`;
}

/** The abstention as the API words it, the same every time. */
export const ABSTENTION_FALLBACK = "I can't find that in the documents you can access. If you think a policy should cover it, ask your HR partner.";

/**
 * The one announcement a finished turn makes to screen readers (never one
 * per sentence): the answer itself, or why there is none. Empty while the
 * answer is still arriving.
 */
export function announcementOf(turn: Turn | undefined): string {
  if (turn === undefined || turn.status === "streaming") {
    return "";
  }
  if (turn.status === "stopped") {
    return "The answer was stopped.";
  }
  if (turn.status === "failed") {
    return `${turn.failure?.title ?? "No answer"}. ${turn.failure?.detail ?? ""}`.trim();
  }
  if (turn.completed?.abstained) {
    return turn.completed.message ?? ABSTENTION_FALLBACK;
  }
  const text = withoutMarkers(turn.sentences.map((sentence) => sentence.text).join(" "));
  const sources = turn.sources.length === 1 ? "1 source" : `${turn.sources.length} sources`;
  return [isModelless(turn) ? turn.completed?.message : null, text, `Answer complete, with ${sources}.`].filter(Boolean).join(" ");
}
