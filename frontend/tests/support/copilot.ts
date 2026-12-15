import type { ActionCard, RunEvent, RunEventOf } from "@/lib/copilot/events";
import type { Run, RunSummary, Thread, ThreadSummary } from "@/lib/copilot/queries";
import { resetRunSessions, runStreamDeps } from "@/lib/copilot/run-sessions";
import type { RunStreamOptions } from "@/lib/copilot/run-stream";
import type { StreamState } from "@/lib/notifications/resumable-event-source";

/*
 * Fixtures for Vera's conversation: the event logs of a few runs (a leave
 * proposal, a cited answer about the on-call policy, a paused one), the
 * stream text the API writes, conversations and runs as the API reads them,
 * and a stand-in for the run streams the page opens.
 */

export const THREAD_ID = "0193a7c2-0000-7000-8000-0000000000a1";
export const OTHER_THREAD_ID = "0193a7c2-0000-7000-8000-0000000000a2";
export const RUN_ID = "0193a7c2-0000-7000-8000-0000000000b1";
export const EARLIER_RUN_ID = "0193a7c2-0000-7000-8000-0000000000b0";
export const NEXT_RUN_ID = "0193a7c2-0000-7000-8000-0000000000b2";
export const ACTION_ID = "0193a7c2-0000-7000-8000-0000000000c1";
export const SECOND_ACTION_ID = "0193a7c2-0000-7000-8000-0000000000c2";
export const USER_ID = "0193a7c2-0000-7000-8000-0000000000d1";
export const POLICY_DOCUMENT = "0193a7c2-0000-7000-8000-0000000000e1";
export const POLICY_VERSION = "0193a7c2-0000-7000-8000-0000000000e2";
export const POLICY_CHUNK = "0193a7c2-0000-7000-8000-0000000000e3";

export const LEAVE_QUESTION = "apply casual leave next Thu–Fri";
export const ONCALL_QUESTION = "who is out next week and does that break our on-call policy?";

const TS = "2026-10-22T04:30:00Z";

let seq = 0;

/** Numbers the events of one run from 1, as the API does. */
export function resetSeq(from = 0) {
  seq = from;
}

function next() {
  seq += 1;
  return { seq, ts: TS };
}

export function queued(position = 2, wait_seconds = 20): RunEventOf<"run.queued"> {
  return { type: "run.queued", ...next(), position, wait_seconds };
}

export function started(resumed = false): RunEventOf<"run.started"> {
  return {
    type: "run.started",
    ...next(),
    resumed,
    route: resumed ? null : { route: "single", intent: "request_leave", needs_plan: false, specialists: ["time"], standalone_question: "Apply casual leave on Thu 29 Oct and Fri 30 Oct." },
  };
}

export function nodeStarted(node: RunEventOf<"node.started">["node"], overrides: Partial<RunEventOf<"node.started">> = {}): RunEventOf<"node.started"> {
  return { type: "node.started", ...next(), node, ...overrides };
}

export function toolCalled(tool: string, args: Record<string, unknown>, call_id = `call-${tool}`): RunEventOf<"tool.called"> {
  return { type: "tool.called", ...next(), call_id, task_id: "task-1", tool, args };
}

export function toolReturned(call_id: string, summary: string, ok = true): RunEventOf<"tool.returned"> {
  return { type: "tool.returned", ...next(), call_id, ok, summary, error: ok ? null : "The tool failed in a test.", ms: 40 };
}

export function passageCitation(n = 1): RunEventOf<"citation"> {
  return {
    type: "citation",
    ...next(),
    n,
    kind: "passage",
    title: "On-call policy",
    document_id: POLICY_DOCUMENT,
    version_id: POLICY_VERSION,
    chunk_id: POLICY_CHUNK,
    quote: "Each on-call rota keeps at least five people available every week.",
    tool: null,
  };
}

export function factCitation(n = 2): RunEventOf<"citation"> {
  return { type: "citation", ...next(), n, kind: "tool", title: "Who is out next week", quote: "Arjun Mehta and Kabir Rao are on leave from 2 Nov.", tool: "who_is_out" };
}

export function delta(index: number, text: string, citations: number[] = []): RunEventOf<"answer.delta"> {
  return { type: "answer.delta", ...next(), index, text, citations };
}

/** The casual leave proposal of the leave journey, as its card. */
export function leaveCard(overrides: Partial<ActionCard> = {}): ActionCard {
  return {
    id: ACTION_ID,
    ordinal: 1,
    tool: "request_leave",
    summary: "Casual leave, Thu 29 Oct – Fri 30 Oct 2026, 2 days",
    preview: {
      title: "Leave request",
      rows: [
        { label: "Leave type", after: "Casual leave (CL)" },
        { label: "Dates", after: "Thu 29 Oct – Fri 30 Oct 2026" },
        { label: "Casual leave balance", before: "8 days", after: "6 days" },
      ],
      flags: [],
      notes: ["Your manager, Arjun Mehta, decides on it."],
    },
    preview_sha256: "a".repeat(64),
    risk: "low",
    status: "proposed",
    editable: ["leave_type", "start", "end", "reason"],
    expires_at: "2026-10-23T04:30:00Z",
    result: null,
    error: null,
    args: { leave_type: "CL", start: "2026-10-29", end: "2026-10-30", reason: "Family visit" },
    ...overrides,
  };
}

/** A second proposal, for batches. */
export function regularisationCard(overrides: Partial<ActionCard> = {}): ActionCard {
  return leaveCard({
    id: SECOND_ACTION_ID,
    ordinal: 2,
    tool: "request_regularisation",
    summary: "Fix Mon 26 Oct: in at 09:30, out at 18:00",
    preview: { title: "Attendance correction", rows: [{ label: "Check-in", before: "—", after: "09:30" }], flags: ["missing_punch"] },
    preview_sha256: "b".repeat(64),
    risk: "medium",
    editable: ["check_in", "check_out", "reason"],
    args: { work_date: "2026-10-26", check_in: "09:30", check_out: "18:00", reason: "Forgot to clock in" },
    ...overrides,
  });
}

export function approvalRequired(actions: ActionCard[] = [leaveCard()]): RunEventOf<"approval.required"> {
  return { type: "approval.required", ...next(), actions };
}

export function actionExecuted(ok = true, action_id = ACTION_ID): RunEventOf<"action.executed"> {
  return { type: "action.executed", ...next(), action_id, ok, code: ok ? "LV-0042" : null, status: ok ? "pending" : null, link: ok ? "/app/leave" : null, error: ok ? null : "insufficient-balance" };
}

export function completed(outcome: RunEventOf<"run.completed">["outcome"] = "answered", notices: RunEventOf<"run.completed">["notices"] = []): RunEventOf<"run.completed"> {
  return {
    type: "run.completed",
    ...next(),
    outcome,
    usage: { calls: 3, tokens_in: 1200, tokens_out: 300, active_ms: 2400, budget_calls: 10, budget_tokens: 12000 },
    notices,
  };
}

export function failed(message = "Vera could not finish this answer."): RunEventOf<"run.failed"> {
  return { type: "run.failed", ...next(), code: "internal", message };
}

export function cancelled(): RunEventOf<"run.cancelled"> {
  return { type: "run.cancelled", ...next() };
}

export function interrupted(): RunEventOf<"run.interrupted"> {
  return { type: "run.interrupted", ...next(), reason: "lease_expired", resumable: true };
}

export function degraded(): RunEventOf<"degraded"> {
  return { type: "degraded", ...next(), reason: "quota", links: [{ label: "Apply for leave", href: "/app/leave" }] };
}

/** The leave journey up to the proposal: queued, started, a balance look-up, the card. */
export function leaveProposalLog(): RunEvent[] {
  resetSeq();
  return [
    queued(2, 20),
    started(),
    nodeStarted("route"),
    toolCalled("get_leave_balances", { leave_type: "CL" }),
    toolReturned("call-get_leave_balances", "8 days of casual leave left"),
    toolCalled("request_leave", { leave_type: "CL", start: "2026-10-29", end: "2026-10-30", reason: "Family visit" }),
    toolReturned("call-request_leave", "Proposed casual leave for 2 days"),
    delta(0, "Here is the request for you to check."),
    approvalRequired(),
  ];
}

/** What follows an approval: the change made, a confirmation, the end. */
export function leaveExecutedLog(): RunEvent[] {
  resetSeq(9);
  return [started(true), actionExecuted(), delta(1, "Done: LV-0042 is with Arjun Mehta for approval."), completed("executed")];
}

/** The on-call answer: a fact and a passage, cited, then the end. */
export function onCallLog(): RunEvent[] {
  resetSeq();
  return [
    started(),
    nodeStarted("plan"),
    nodeStarted("specialist", { specialist: "time", task_id: "t1" }),
    nodeStarted("knowledge", { specialist: "knowledge", task_id: "t2" }),
    toolCalled("who_is_out", { from: "2026-11-02", to: "2026-11-06" }),
    toolReturned("call-who_is_out", "2 people are out next week"),
    passageCitation(1),
    factCitation(2),
    delta(0, "Two people are out next week: Arjun Mehta and Kabir Rao [2]."),
    delta(1, "The on-call policy needs at least five people each week [1], so the rota still holds."),
    completed("answered"),
  ];
}

/** An event as the API writes it on the stream. */
export function frame(event: RunEvent): string {
  return `event: ${event.type}\nid: ${event.seq}\ndata: ${JSON.stringify(event)}\n\n`;
}

/** The stream's whole text. */
export function streamText(events: readonly RunEvent[]): string {
  return events.map(frame).join("");
}

/* The conversation and its runs, as the API reads them. */

export function runSummary(overrides: Partial<RunSummary> = {}): RunSummary {
  return {
    id: RUN_ID,
    thread_id: THREAD_ID,
    user_id: USER_ID,
    user_name: "Priya Sharma",
    status: "waiting_approval",
    outcome: null,
    route: "single",
    message: LEAVE_QUESTION,
    queued_at: TS,
    started_at: TS,
    ended_at: null,
    usage: { calls: 2, tokens_in: 900, tokens_out: 120, active_ms: 1400, budget_calls: 10, budget_tokens: 12000 },
    ...overrides,
  };
}

export function thread(overrides: Partial<Thread> = {}): Thread {
  return {
    id: THREAD_ID,
    title: "Casual leave next week",
    updated_at: TS,
    last_run_at: TS,
    open_run_id: RUN_ID,
    messages: [{ id: "m1", role: "user", content: LEAVE_QUESTION, run_id: RUN_ID, created_at: TS }],
    runs: [runSummary()],
    ...overrides,
  };
}

export function threadSummary(overrides: Partial<ThreadSummary> = {}): ThreadSummary {
  return { id: THREAD_ID, title: "Casual leave next week", updated_at: TS, last_run_at: TS, open_run_id: null, ...overrides };
}

export function run(overrides: Partial<Run> = {}): Run {
  return {
    id: RUN_ID,
    thread_id: THREAD_ID,
    status: "queued",
    queued_at: TS,
    usage: { calls: 0, tokens_in: 0, tokens_out: 0, active_ms: 0, budget_calls: 10, budget_tokens: 12000 },
    version: 1,
    actions: [],
    ...overrides,
  };
}

/** A JSON answer from the API. */
export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

/* The run streams the page opens, without a network. */

export interface FakeRunStream {
  runId: string;
  after: number;
  options: RunStreamOptions;
  closed: boolean;
  /** Delivers events as the stream would. */
  emit: (...events: RunEvent[]) => void;
  setState: (state: StreamState) => void;
}

/**
 * Swaps the streams of `lib/copilot/run-sessions` for fakes the test drives;
 * call it in `beforeEach`. Every stream the page opens is kept, newest last.
 */
export function fakeRunStreams() {
  resetRunSessions();
  const streams: FakeRunStream[] = [];
  const unauthorized = { count: 0 };
  runStreamDeps.onUnauthorized = () => {
    unauthorized.count += 1;
  };
  runStreamDeps.openRunStream = (options) => {
    const stream: FakeRunStream = {
      runId: options.runId,
      after: options.after ?? 0,
      options,
      closed: false,
      emit: (...events) => events.forEach((event) => options.onEvent(event)),
      setState: (state) => options.onStateChange?.(state),
    };
    streams.push(stream);
    options.onStateChange?.("open");
    return {
      close: () => {
        stream.closed = true;
      },
    };
  };
  return {
    streams,
    unauthorized,
    /** The newest stream of `runId`. */
    of(runId: string): FakeRunStream {
      const found = streams.filter((stream) => stream.runId === runId).at(-1);
      if (!found) {
        throw new Error(`No stream was opened for run ${runId}.`);
      }
      return found;
    },
  };
}
