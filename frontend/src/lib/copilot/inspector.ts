import type {
  CopilotActionCard,
  CopilotActionStatus,
  CopilotCheckpointView,
  CopilotRunOutcome,
  CopilotRunStatus,
  CopilotRunUsage,
  CopilotStep,
} from "@/lib/api/types";
import type { components } from "@/lib/api/schema";

import { GRAPH_NODES, TASK_NODES, stepLabel, taskText, type GraphNodeName, type RunEvent, type SpecialistName } from "./graph";

/*
 * What the Run Inspector works out from a run's events: a timeline with one
 * bar per step and task, the arguments each tool was called with, and the
 * schedule that replays the events over the graph. Plain arithmetic, tested
 * without a browser.
 *
 * Time on the timeline is the run's active time: a wait for the asker's
 * decision, or for a stopped run to be resumed, is cut out and marked, so a
 * run approved the next morning still reads as the few seconds it worked.
 * Where every event carries the same time (a frozen clock, as in tests and
 * demos replayed from recordings), the steps are laid end to end from their
 * own durations instead.
 */

/** The events in order, each once: a reconnect may have delivered some twice. */
export function inOrder(events: readonly RunEvent[]): RunEvent[] {
  const bySeq = new Map<number, RunEvent>();
  for (const event of events) {
    bySeq.set(event.seq, event);
  }
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
}

/** A pause in the run: waiting for a decision, or stopped until resumed. */
export interface TimelineBreak {
  /** Where on the timeline it falls. */
  atMs: number;
  waitedMs: number;
  kind: "approval" | "interrupted";
}

export type BarState = "done" | "running" | "waiting" | "cut";

export interface TimelineBar {
  /** Unique per bar: a step that ran twice (before and after a pause) has two. */
  id: string;
  node: GraphNodeName;
  taskId: string | null;
  specialist: SpecialistName | null;
  label: string;
  startMs: number;
  endMs: number;
  /** "cut": it never finished (the run failed, was cancelled, or paused in it and ran it again). */
  state: BarState;
  startedSeq: number;
  endedSeq: number | null;
}

export interface Timeline {
  bars: TimelineBar[];
  breaks: TimelineBreak[];
  totalMs: number;
  /** Where to draw the axis' marks, in milliseconds from the start. */
  ticks: number[];
  /** Whether the events' own times were used; false on a frozen clock. */
  realTime: boolean;
}

/** Times on the timeline: active time from the first event, or durations laid end to end. */
interface Clocked {
  event: RunEvent;
  atMs: number;
}

const PAUSE_START: Partial<Record<RunEvent["type"], TimelineBreak["kind"]>> = {
  "approval.required": "approval",
  "run.interrupted": "interrupted",
};

/** Each event's time on the run's active clock, with the pauses cut out. */
function activeTimes(events: readonly RunEvent[]): { clocked: Clocked[]; breaks: TimelineBreak[] } {
  const start = Date.parse(events[0]?.ts ?? "");
  const breaks: TimelineBreak[] = [];
  let cut = 0;
  let pause: { from: number; kind: TimelineBreak["kind"] } | null = null;
  const clocked = events.map((event) => {
    const at = Date.parse(event.ts) - start;
    if (pause !== null && event.type === "run.started") {
      const waited = Math.max(0, at - pause.from);
      breaks.push({ atMs: pause.from - cut, waitedMs: waited, kind: pause.kind });
      cut += waited;
      pause = null;
    }
    const kind = PAUSE_START[event.type];
    if (kind && pause === null) {
      pause = { from: at, kind };
    }
    return { event, atMs: Math.max(0, at - cut) };
  });
  return { clocked, breaks };
}

/**
 * Each event's time when the clock stood still: a step starts when the last
 * step to finish before it finished, and ends its own duration later, so
 * tasks that ran side by side still overlap.
 */
function laidEndToEnd(events: readonly RunEvent[]): Clocked[] {
  const startedAt = new Map<string, number>();
  let latestEnd = 0;
  return events.map((event) => {
    if (event.type === "node.started") {
      startedAt.set(barKey(event.node, event.task_id), latestEnd);
      return { event, atMs: latestEnd };
    }
    if (event.type === "node.completed") {
      const end = (startedAt.get(barKey(event.node, event.task_id)) ?? latestEnd) + event.ms;
      latestEnd = Math.max(latestEnd, end);
      return { event, atMs: end };
    }
    return { event, atMs: latestEnd };
  });
}

function barKey(node: GraphNodeName, taskId: string | null | undefined): string {
  return TASK_NODES.has(node) && taskId ? `${node}:${taskId}` : node;
}

/** The events with their times on the timeline, and whether those came from the events' own clock. */
function clockedEvents(events: readonly RunEvent[]): { clocked: Clocked[]; breaks: TimelineBreak[]; realTime: boolean } {
  const ordered = inOrder(events);
  const times = new Set(ordered.map((event) => event.ts));
  if (times.size <= 1) {
    return { clocked: laidEndToEnd(ordered), breaks: [], realTime: false };
  }
  return { ...activeTimes(ordered), realTime: true };
}

/** Marks about six apart, on a round step: 50 ms, 100 ms, 250 ms, 1 s, 2 s, 5 s, … */
export function axisTicks(totalMs: number): number[] {
  const steps = [10, 20, 50, 100, 250, 500, 1_000, 2_000, 5_000, 10_000, 15_000, 30_000, 60_000];
  const step = steps.find((candidate) => totalMs / candidate <= 6) ?? 60_000 * Math.ceil(totalMs / 360_000);
  return Array.from({ length: Math.floor(totalMs / step) + 1 }, (_, index) => index * step);
}

/** The run's timeline: a bar per step and task, from its start to its end, and the pauses. */
export function timelineOf(events: readonly RunEvent[]): Timeline {
  const { clocked, breaks, realTime } = clockedEvents(events);
  const open = new Map<string, TimelineBar>();
  const bars: TimelineBar[] = [];
  const lastMs = clocked.at(-1)?.atMs ?? 0;

  for (const { event, atMs } of clocked) {
    if (event.type === "node.started") {
      const key = barKey(event.node, event.task_id);
      // A step started again: a run of it that was waiting keeps saying so; one that was simply cut short says that.
      const earlier = open.get(key);
      if (earlier && earlier.state === "running") {
        earlier.state = "cut";
      }
      const bar: TimelineBar = {
        id: `${key}#${event.seq}`,
        node: event.node,
        taskId: TASK_NODES.has(event.node) ? (event.task_id ?? null) : null,
        specialist: event.specialist ?? null,
        label: stepLabel({ node: event.node, specialist: event.specialist ?? null }),
        startMs: atMs,
        endMs: atMs,
        state: "running",
        startedSeq: event.seq,
        endedSeq: null,
      };
      open.set(key, bar);
      bars.push(bar);
    } else if (event.type === "node.completed") {
      const bar = open.get(barKey(event.node, event.task_id));
      if (bar) {
        bar.state = "done";
        bar.endMs = realTime ? Math.max(atMs, bar.startMs + event.ms) : atMs;
        bar.endedSeq = event.seq;
        open.delete(barKey(event.node, event.task_id));
      }
    } else if (PAUSE_START[event.type]) {
      open.forEach((bar) => (bar.state = "waiting"));
    } else if (event.type === "run.failed" || event.type === "run.cancelled") {
      open.forEach((bar) => (bar.state = "cut"));
    }
  }
  // Bars still open run to the last event (a pause ends them where it began).
  for (const bar of bars) {
    if (bar.endedSeq === null) {
      const pause = breaks.find((item) => item.atMs >= bar.startMs);
      bar.endMs = Math.max(bar.startMs, pause?.atMs ?? lastMs);
    }
  }
  const totalMs = Math.max(lastMs, ...bars.map((bar) => bar.endMs), 1);
  return { bars, breaks, totalMs, ticks: axisTicks(totalMs), realTime };
}

/** "420 ms", "1.8 s", "2 min 5 s": a duration as the Inspector writes it. */
export function formatDuration(ms: number): string {
  if (ms < 1_000) {
    return `${Math.round(ms)} ms`;
  }
  if (ms < 60_000) {
    return `${(ms / 1_000).toLocaleString("en-IN", { maximumFractionDigits: 1 })} s`;
  }
  const minutes = Math.floor(ms / 60_000);
  if (minutes < 60) {
    const seconds = Math.round((ms % 60_000) / 1_000);
    return seconds === 0 ? `${minutes} min` : `${minutes} min ${seconds} s`;
  }
  const hours = Math.floor(minutes / 60);
  return minutes % 60 === 0 ? `${hours} h` : `${hours} h ${minutes % 60} min`;
}

/* Tools */

export interface ToolCall {
  callId: string;
  taskId: string;
  tool: string;
  args: Record<string, unknown>;
}

/** Every tool call of the run, by its id: what the timeline and steps show as the tool's input. */
export function toolCallsOf(events: readonly RunEvent[]): Map<string, ToolCall> {
  const calls = new Map<string, ToolCall>();
  for (const event of events) {
    if (event.type === "tool.called") {
      calls.set(event.call_id, { callId: event.call_id, taskId: event.task_id, tool: event.tool, args: event.args });
    }
  }
  return calls;
}

/** A value as indented JSON, for a tool's input or a result read by people. */
export function prettyJson(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

/* Replay */

/** The shortest pause before a step's own event, so the eye can follow the graph. */
const MIN_STEP_MS = 120;
/** The longest pause between two events: long waits are not worth watching. */
const MAX_PAUSE_MS = 1_200;

const REPLAY_SPEEDS = [1, 2, 4, 8] as const;
export type ReplaySpeed = (typeof REPLAY_SPEEDS)[number];
export const SPEEDS: readonly ReplaySpeed[] = REPLAY_SPEEDS;

/**
 * How long to wait before applying each event when replaying at 1×: the time
 * between it and the one before on the run's active clock, at least a beat
 * for a step's start or end, and never more than a little over a second.
 */
export function replaySchedule(events: readonly RunEvent[]): number[] {
  const { clocked } = clockedEvents(events);
  return clocked.map(({ event, atMs }, index) => {
    const since = index === 0 ? 0 : atMs - clocked[index - 1]!.atMs;
    const isStep = event.type === "node.started" || event.type === "node.completed";
    return Math.min(MAX_PAUSE_MS, Math.max(isStep ? MIN_STEP_MS : 0, since));
  });
}

/* Words: what the Inspector and the runs list say about a run */

type Schemas = components["schemas"];
export type RouteKind = Schemas["RouteKind"];
export type GuardCheck = Schemas["GuardCheck"];
export type Tone = "neutral" | "brand" | "success" | "warning" | "danger";

export const RUN_STATUS_LABELS: Record<CopilotRunStatus, string> = {
  queued: "Queued",
  running: "Running",
  waiting_approval: "Waiting for approval",
  completed: "Completed",
  failed: "Failed",
  interrupted: "Stopped",
  cancelled: "Cancelled",
};

export const RUN_STATUS_TONES: Record<CopilotRunStatus, Tone> = {
  queued: "neutral",
  running: "brand",
  waiting_approval: "warning",
  completed: "success",
  failed: "danger",
  interrupted: "warning",
  cancelled: "neutral",
};

export const OUTCOME_LABELS: Record<CopilotRunOutcome, string> = {
  answered: "Answered",
  executed: "Carried out",
  rejected: "Rejected by the asker",
  partial: "Partly done",
  degraded: "Paused, links given",
  refused: "Declined safely",
  expired: "Expired undecided",
};

export const OUTCOME_TONES: Record<CopilotRunOutcome, Tone> = {
  answered: "success",
  executed: "success",
  rejected: "neutral",
  partial: "warning",
  degraded: "warning",
  refused: "neutral",
  expired: "neutral",
};

export const ROUTE_LABELS: Record<RouteKind, string> = {
  direct: "Direct answer",
  single: "One specialist",
  multi: "A plan of several tasks",
};

export const ACTION_STATUS_LABELS: Record<CopilotActionStatus, string> = {
  proposed: "Waiting for a decision",
  approved: "Approved",
  rejected: "Rejected",
  expired: "Expired",
  cancelled: "Cancelled",
  executed: "Carried out",
  failed: "Failed",
};

export const CHECK_LABELS: Record<GuardCheck, string> = {
  input: "Input check",
  numbers: "Numbers match the sources",
  citations: "Every claim cited",
  scope: "Within what the asker may see",
  support: "Supported by the sources",
  leakage: "No instructions repeated",
  secrets: "No secrets repeated",
  tool_scope: "Within the token's scopes",
  safety: "Within the disclosure policy",
};

const COUNT = new Intl.NumberFormat("en-IN");

function plural(count: number, one: string, many: string): string {
  return `${COUNT.format(count)} ${count === 1 ? one : many}`;
}

/** "3 of 8 model calls" and "1,240 of 6,000 tokens": what the run spent against its budget. */
export function budgetText(usage: CopilotRunUsage): { calls: string; tokens: string } {
  const tokens = usage.tokens_in + usage.tokens_out;
  return {
    calls: `${COUNT.format(usage.calls)} of ${plural(usage.budget_calls, "model call", "model calls")}`,
    tokens: `${COUNT.format(tokens)} of ${plural(usage.budget_tokens, "token", "tokens")}`,
  };
}

/** Tokens in and out together, for a column of the runs list. */
export function tokenCount(usage: CopilotRunUsage): string {
  return COUNT.format(usage.tokens_in + usage.tokens_out);
}

/** How a model call used the recordings: answered live, from a recording, or live and recorded. */
export function cassetteText(cassette: string | null | undefined): string {
  switch (cassette) {
    case "hit":
      return "Answered from a recording";
    case "recorded":
      return "Live, and recorded";
    case "none":
    case null:
    case undefined:
      return "Live";
    default:
      return cassette;
  }
}

/** "copilot.route, version 3", or the model's own name when the call had no prompt of its own. */
export function promptText(promptId: string | null, version: number | null): string | null {
  if (promptId === null) {
    return null;
  }
  return version === null ? promptId : `${promptId}, version ${version}`;
}

/** "Time specialist, task 1 of the plan": a step of the run as its title. */
export function stepTitle(step: Pick<CopilotStep, "node" | "specialist" | "task_id">): string {
  const label = stepLabel({ node: step.node, specialist: step.specialist ?? null });
  const task = TASK_NODES.has(step.node) ? taskText(step.task_id ?? null) : null;
  return task ? `${label}, ${task}` : label;
}

/** "2 model calls · 1 tool · 3 checks": what a step did, for its folded line. */
export function stepCounts(step: Pick<CopilotStep, "calls" | "tools" | "verdicts">): string {
  const parts = [
    [step.calls?.length ?? 0, "model call", "model calls"],
    [step.tools?.length ?? 0, "tool", "tools"],
    [step.verdicts?.length ?? 0, "check", "checks"],
  ] as const;
  return parts
    .filter(([count]) => count > 0)
    .map(([count, one, many]) => plural(count, one, many))
    .join(" · ");
}

/** What came of a proposed action once it was decided: the record it made, or why it failed. */
export function actionResultText(action: Pick<CopilotActionCard, "result" | "error">): string | null {
  const { result } = action;
  if (result) {
    if (!result.ok) {
      return result.error ?? result.detail ?? "It could not be carried out.";
    }
    const made = [result.code, result.detail].filter(Boolean).join(": ");
    const approver = result.approver ? `, waiting for ${result.approver}` : "";
    return made ? `${made}${approver}` : `Done${approver}`;
  }
  return action.error ?? null;
}

/** The runs a person sees: their own, or an admin's view of everyone's or one person's. */
export function runsHeading(personName: string | null, everyone: boolean): string {
  if (personName) {
    return `${personName}'s runs`;
  }
  return everyone ? "Everyone's runs" : "Your runs";
}

const KNOWN_NODES: ReadonlySet<string> = new Set(GRAPH_NODES);

/** A step named by the runtime, in words: "Route"; a name the graph does not draw (its start, say) is spelled out. */
export function nodeWord(name: string): string {
  if (KNOWN_NODES.has(name)) {
    return stepLabel({ node: name as GraphNodeName, specialist: null });
  }
  const words = name.replace(/^_+|_+$/g, "").replaceAll("_", " ").trim();
  if (words === "" || words === "start" || words === "input") {
    return "The start";
  }
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** "After Route" and "Next: Plan", or "The run ended here": a checkpoint as the list names it. */
export function checkpointText(checkpoint: Pick<CopilotCheckpointView, "node" | "next">): { after: string; next: string } {
  const after = nodeWord(checkpoint.node);
  return {
    after: after === "The start" ? "At the start" : `After ${after}`,
    next: checkpoint.next.length === 0 ? "The run ended here" : `Next: ${checkpoint.next.map(nodeWord).join(", ")}`,
  };
}
