import type {
  ActionCard,
  AnswerSentence,
  DegradedLink,
  FeedbackRating,
  Notice,
  Route,
  RunChart,
  RunCitation,
  RunEvent,
  RunEventOf,
  RunOutcome,
  RunStatus,
  RunUsage,
} from "./events";

/*
 * A run's turn as the page shows it, folded from the run's events. The fold
 * is pure and keyed by each event's `seq`: an event at or below the last one
 * seen changes nothing. So a stream that reconnects and sends an event twice,
 * or a page that reloads and reads every event again from the first, always
 * ends with the same state.
 */

/** Where the run stands; "pending" until its first event arrives. */
export type TurnStatus = RunStatus | "pending";

/** One tool call, from `tool.called` until `tool.returned` settles it. */
export interface ToolCall {
  callId: string;
  taskId: string;
  tool: string;
  args: Record<string, unknown>;
  state: "running" | "ok" | "failed";
  /** What it gave back, in a line; null while it runs. */
  summary: string | null;
  /** Why it gave nothing, when it failed. */
  error: string | null;
}

export interface QueuePlace {
  /** Its place in the queue, from 1 (1: it is next). */
  position: number;
  waitSeconds: number;
}

export interface TurnState {
  /** The last event folded in; 0 before any. */
  lastSeq: number;
  status: TurnStatus;
  outcome: RunOutcome | null;
  /** The run's place in the queue while it waits for a slot. */
  queue: QueuePlace | null;
  /** True once the run has resumed after a pause (an approval, or an interruption). */
  resumed: boolean;
  route: Route | null;
  tools: ToolCall[];
  /** The numbered sources, by number. */
  sources: RunCitation[];
  /** The released sentences, in order. */
  sentences: AnswerSentence[];
  /** The analytics answers' charts, one per task (a chart sent again for its task replaces it), in the order they came. */
  charts: RunChart[];
  /** Checks that failed, and what was done about them. */
  flags: RunEventOf<"guard.flagged">[];
  /** The proposed changes, by ordinal; a card sent again (its preview changed) replaces the one with its id. */
  actions: ActionCard[];
  /** The `seq` of that `approval.required`, so a card sent again (a changed preview) can be told from the first. */
  approvalSeq: number | null;
  /** How each executed change ended, by action id. */
  executed: Record<string, RunEventOf<"action.executed">>;
  usage: RunUsage | null;
  notices: Notice[];
  degraded: { reason: string; links: DegradedLink[] } | null;
  failure: { code: string; message: string } | null;
  feedback: FeedbackRating | null;
  /** Every event folded in, in order: the graph replays them. */
  events: RunEvent[];
}

export function emptyTurn(): TurnState {
  return {
    lastSeq: 0,
    status: "pending",
    outcome: null,
    queue: null,
    resumed: false,
    route: null,
    tools: [],
    sources: [],
    sentences: [],
    charts: [],
    flags: [],
    actions: [],
    approvalSeq: null,
    executed: {},
    usage: null,
    notices: [],
    degraded: null,
    failure: null,
    feedback: null,
    events: [],
  };
}

/** True once the run has ended one way or another; an interrupted run can still be resumed. */
export function isFinished(status: TurnStatus): boolean {
  return status === "completed" || status === "failed" || status === "cancelled" || status === "interrupted";
}

/** True while the run holds its conversation: the next message has to wait for it. */
export function isOpen(status: TurnStatus): boolean {
  return status === "pending" || status === "queued" || status === "running" || status === "waiting_approval";
}

/** `items` with `item` in place of the one `sameAs` matches, or added and sorted by `order`. */
function upsert<T>(items: readonly T[], item: T, sameAs: (other: T) => boolean, order: (value: T) => number): T[] {
  return [...items.filter((other) => !sameAs(other)), item].sort((a, b) => order(a) - order(b));
}

function settleTool(tools: readonly ToolCall[], returned: RunEventOf<"tool.returned">): ToolCall[] {
  return tools.map((call) =>
    call.callId === returned.call_id
      ? { ...call, state: returned.ok ? "ok" : "failed", summary: returned.summary, error: returned.error ?? null }
      : call,
  );
}

/** What one event changes, before the bookkeeping every event shares. */
function apply(state: TurnState, event: RunEvent): TurnState {
  switch (event.type) {
    case "run.queued":
      return { ...state, status: "queued", queue: { position: event.position, waitSeconds: event.wait_seconds } };
    case "run.started":
      return { ...state, status: "running", queue: null, resumed: state.resumed || event.resumed, route: event.route ?? state.route };
    case "run.interrupted":
      return { ...state, status: "interrupted", queue: null };
    case "node.started":
    case "node.completed":
      // A step can only run in a running run; this also covers a stream read from the middle.
      return state.status === "pending" || state.status === "queued" ? { ...state, status: "running", queue: null } : state;
    case "tool.called": {
      const call: ToolCall = { callId: event.call_id, taskId: event.task_id, tool: event.tool, args: event.args, state: "running", summary: null, error: null };
      return { ...state, tools: [...state.tools.filter((other) => other.callId !== event.call_id), call] };
    }
    case "tool.returned":
      return { ...state, tools: settleTool(state.tools, event) };
    case "citation":
      return { ...state, sources: upsert(state.sources, event, (other) => other.n === event.n, (source) => source.n) };
    case "answer.delta":
      return { ...state, sentences: upsert(state.sentences, event, (other) => other.index === event.index, (sentence) => sentence.index) };
    case "guard.flagged":
      return { ...state, flags: [...state.flags, event] };
    case "approval.required":
      return {
        ...state,
        status: "waiting_approval",
        actions: event.actions.reduce((cards, card) => upsert(cards, card, (other) => other.id === card.id, (action) => action.ordinal), state.actions),
        approvalSeq: event.seq,
      };
    case "action.executed":
      return { ...state, executed: { ...state.executed, [event.action_id]: event } };
    case "run.completed":
      return { ...state, status: "completed", queue: null, outcome: event.outcome, usage: event.usage, notices: event.notices ?? [] };
    case "run.failed":
      return { ...state, status: "failed", queue: null, failure: { code: event.code, message: event.message } };
    case "run.cancelled":
      return { ...state, status: "cancelled", queue: null };
    case "degraded":
      return { ...state, degraded: { reason: event.reason, links: event.links ?? [] } };
    case "feedback.recorded":
      return { ...state, feedback: event.rating };
    case "chart":
      return { ...state, charts: upsert(state.charts, event, (other) => other.task_id === event.task_id, (chart) => chart.seq) };
  }
}

/** The turn after `event`; the same state when the event was seen already. */
export function reduceTurn(state: TurnState, event: RunEvent): TurnState {
  if (event.seq <= state.lastSeq) {
    return state;
  }
  return { ...apply(state, event), lastSeq: event.seq, events: [...state.events, event] };
}

/** The turn after all of `events`, in the order given. */
export function foldEvents(events: readonly RunEvent[], state: TurnState = emptyTurn()): TurnState {
  return events.reduce(reduceTurn, state);
}
