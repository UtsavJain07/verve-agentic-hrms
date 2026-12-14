import { api } from "@/lib/api/client";
import { OFFLINE_PROBLEM, unwrap } from "@/lib/api/request";
import type { components } from "@/lib/api/schema";
import { parseRetryAfter } from "@/lib/auth/sign-in";
import { waitText } from "@/lib/careers/apply";
import { SseParser } from "@/lib/notifications/sse-parser";
import { isProblem, type Problem } from "@/lib/problem";
import { describeProblem, type ProblemMessage } from "@/lib/problem-messages";

import { parseAskEvent, type AskEvent } from "./ask-events";

type Schemas = components["schemas"];

/*
 * Asking the policies a question from the browser. The answer is a stream of
 * events (see ask-events.ts) sent in reply to a POST, which the browser's
 * EventSource cannot make, so the stream is read with fetch() and the same
 * parser the notification stream uses. Like every change, the POST goes
 * through this web app's proxy with the CSRF header.
 */

/** The ask route, through the proxy. */
export const ASK_PATH = "/api/proxy/knowledge/ask";

/** The API's limits on a question and on what it is sent with. */
export const QUESTION_MIN = 3;
export const QUESTION_MAX = 500;
export const HISTORY_MAX_TURNS = 2;
export const HISTORY_ANSWER_MAX = 1_200;

/** An earlier question of the conversation and the answer it got, for a follow-up that leans on them. */
export type AskTurn = Schemas["AskTurn"];

export interface AskInput {
  question: string;
  history: readonly AskTurn[];
  /** Asks about this one policy; left out, about every policy the person may read. */
  documentId?: string;
}

export type AskOutcome =
  /** The stream ended with `answer.completed`. */
  | { kind: "completed" }
  /** The person stopped it. */
  | { kind: "stopped" }
  /** The stream broke off, or ended, before the answer was complete. */
  | { kind: "interrupted" }
  /** The API refused the question before any answer began: a 422, a 429 or another failure. */
  | { kind: "refused"; problem: Problem; retryAfterSeconds: number | null }
  /** The session is over (401): the page goes to sign in. */
  | { kind: "signed-out" }
  /** No answer came back at all. */
  | { kind: "offline" };

export interface AskOptions {
  signal: AbortSignal;
  /** Every event of the answer, in order, as soon as it arrives. */
  onEvent: (event: AskEvent) => void;
  fetch?: typeof fetch;
}

/** The request body: the API's field names, and no `document_id` unless there is one. */
export function askBody({ question, history, documentId }: AskInput): string {
  const body: Schemas["AskRequest"] = {
    question: question.trim(),
    history: history.map((turn) => ({ question: turn.question, answer: turn.answer.slice(0, HISTORY_ANSWER_MAX) })),
    ...(documentId === undefined ? {} : { document_id: documentId }),
  };
  return JSON.stringify(body);
}

function unexpectedAnswer(status: number): Problem {
  return {
    type: "about:blank",
    title: "Unexpected answer",
    status,
    detail: "The answer did not arrive as expected. Try asking again.",
  };
}

function isEventStream(response: Response): boolean {
  return (response.headers.get("content-type") ?? "").split(";")[0]?.trim().toLowerCase() === "text/event-stream";
}

async function refusal(response: Response): Promise<AskOutcome> {
  const answer: unknown = await response.json().catch(() => null);
  return {
    kind: "refused",
    problem: isProblem(answer) ? answer : unexpectedAnswer(response.status),
    retryAfterSeconds: parseRetryAfter(response.headers.get("retry-after")),
  };
}

/** Reads the stream to its end, handing on each event it knows. Throws when the stream breaks or is stopped. */
async function readEvents(body: ReadableStream<Uint8Array>, onEvent: (event: AskEvent) => void): Promise<void> {
  const parser = new SseParser({
    onMessage: (message) => {
      const event = parseAskEvent(message);
      if (event !== null) {
        onEvent(event);
      }
    },
  });
  const reader = body.getReader();
  const decoder = new TextDecoder();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) {
      parser.feed(decoder.decode());
      return;
    }
    parser.feed(decoder.decode(value, { stream: true }));
  }
}

/**
 * Asks one question and reads its answer, handing each event to `onEvent`
 * as it arrives. Never throws: every way it can end is an outcome. Aborting
 * `signal` stops the answer (the API stops writing it when the connection
 * closes); events already handed on stay with the caller.
 */
export async function askPolicies(input: AskInput, { signal, onEvent, fetch: send = fetch }: AskOptions): Promise<AskOutcome> {
  let response: Response;
  try {
    response = await send(ASK_PATH, {
      method: "POST",
      // The CSRF header: the proxy refuses changes without it.
      headers: { accept: "text/event-stream", "content-type": "application/json", "x-verve-csrf": "1" },
      body: askBody(input),
      cache: "no-store",
      signal,
    });
  } catch {
    return signal.aborted ? { kind: "stopped" } : { kind: "offline" };
  }
  if (response.status === 401) {
    await response.body?.cancel().catch(() => undefined);
    return { kind: "signed-out" };
  }
  if (!response.ok) {
    return refusal(response);
  }
  if (response.body === null || !isEventStream(response)) {
    await response.body?.cancel().catch(() => undefined);
    return { kind: "refused", problem: unexpectedAnswer(response.status), retryAfterSeconds: null };
  }

  // Set as soon as the last event arrives, so a connection that breaks after it changes nothing.
  let completed = false;
  try {
    await readEvents(response.body, (event) => {
      completed ||= event.type === "answer.completed";
      onEvent(event);
    });
  } catch {
    // Stopped, or the connection broke: what arrived before stays with the caller.
  }
  if (completed) {
    return { kind: "completed" };
  }
  return signal.aborted ? { kind: "stopped" } : { kind: "interrupted" };
}

/** A sentence's citation markers, "[1]", "[1, 2]" or "[1][2]", with the space before them. */
const MARKERS = /\s*(?:\[\d+(?:\s*,\s*\d+)*\])+/g;

/** An answer's text without its citation markers, as it is sent back as history. */
export function withoutMarkers(text: string): string {
  return text.replace(MARKERS, "").replace(/\s+/g, " ").trim();
}

/** What a finished turn said, for the history of the next question. */
export interface FinishedTurn {
  question: string;
  /** The released sentences, in order. */
  sentences: readonly string[];
  /** The message shown instead of, or beside, the sentences, if any. */
  message: string | null;
}

/**
 * The history a follow-up question is sent with: the last two finished turns,
 * oldest first, each answer without its markers and cut to the API's limit.
 * A turn that said nothing at all is left out.
 */
export function historyFrom(turns: readonly FinishedTurn[]): AskTurn[] {
  return turns
    .map((turn) => ({ question: turn.question, answer: withoutMarkers(turn.sentences.join(" ")) || (turn.message ?? "") }))
    .filter((turn) => turn.answer !== "")
    .slice(-HISTORY_MAX_TURNS)
    .map((turn) => ({ question: turn.question, answer: turn.answer.slice(0, HISTORY_ANSWER_MAX) }));
}

/** Why a question was refused, in plain words; a 429 says when asking works again, when the API said. */
export function refusalMessage(problem: Problem, retryAfterSeconds: number | null): ProblemMessage {
  const message = describeProblem(problem);
  if (problem.status === 429) {
    const when = retryAfterSeconds === null || retryAfterSeconds <= 0 ? "in a few minutes" : `in ${waitText(retryAfterSeconds)}`;
    return { title: message.title, detail: `You have asked a lot of questions in a short time. You can ask again ${when}.` };
  }
  return message;
}

/** Why an answer did not help, as the API names the reasons. */
export const FEEDBACK_REASONS = ["wrong", "incomplete", "not_cited", "outdated", "other"] as const satisfies readonly Schemas["FeedbackReason"][];
export type FeedbackReason = Schemas["FeedbackReason"];

/** The API's limit on the note sent with feedback. */
export const FEEDBACK_NOTE_MAX = 500;

/** Feedback on one answer; a reason and a note only go with an answer that did not help. */
export interface AnswerFeedback {
  helpful: boolean;
  reason?: FeedbackReason;
  note?: string;
}

/** The body the API takes: a reason (and a note, if any) only when the answer did not help. */
export function feedbackBody(feedback: AnswerFeedback): Schemas["AnswerFeedback"] {
  return feedback.helpful ? { helpful: true } : { helpful: false, reason: feedback.reason ?? "other", note: feedback.note?.trim() || null };
}

/**
 * Records whether an answer helped; later feedback on the same answer
 * replaces earlier feedback. Throws a ProblemError when it is refused or
 * cannot be sent.
 */
export async function sendFeedback(answerId: string, feedback: AnswerFeedback): Promise<void> {
  await unwrap(api.POST("/knowledge/answers/{answer_id}/feedback", { params: { path: { answer_id: answerId } }, body: feedbackBody(feedback) }));
}

/** What to say when an answer broke off or could not be asked for. */
export const INTERRUPTED_MESSAGE: ProblemMessage = {
  title: "The answer stopped arriving",
  detail: "The connection to Verve broke off before the answer was complete. Ask again to get the whole answer.",
};

export const OFFLINE_MESSAGE: ProblemMessage = describeProblem(OFFLINE_PROBLEM);
