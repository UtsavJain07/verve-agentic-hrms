import type { components } from "@/lib/api/schema";
import type { CopilotRunEvent } from "@/lib/api/types";

/*
 * Vera's graph as the web draws it: the same steps and edges as the API's
 * graph (a unit test compares the two), each at a fixed place on a grid, and
 * each step's state worked out from the run's events. Plain data and
 * arithmetic, so it is tested without a browser and costs no React Flow.
 *
 * The grid runs left to right and turns back underneath for the approval
 * steps, so the whole graph stays about three times as wide as it is tall:
 *
 *   row 0                     respond_direct
 *   row 1                     plan
 *   row 2   load_context  guard_in  route      ·       specialist  synthesize  verify
 *   row 3                refuse_safely degraded ·      knowledge                 ·
 *   row 4                                      confirm execute    approval_gate stage_proposals
 */

type Schemas = components["schemas"];

/** A step of the graph (the API's NodeName). */
export type GraphNodeName = Schemas["NodeName"];
export type SpecialistName = Schemas["Specialist"];
/** An event of a run, as its stream sends it. */
export type RunEvent = CopilotRunEvent;

export type GraphVariant = "mini" | "full";

/** Where a step stands. "waiting" is a run paused at it, for a decision or to be resumed. */
export type StepState = "idle" | "running" | "done" | "skipped" | "failed" | "waiting";

/** Where the run stands, from its events. */
export type RunPhase = "queued" | "running" | "waiting" | "interrupted" | "completed" | "failed" | "cancelled";

export type Side = "left" | "right" | "top" | "bottom";

interface NodeSpec {
  label: string;
  column: number;
  row: number;
}

/** Every step, in the order a run meets them, with its name and its place on the grid. */
const NODE_SPECS: Record<GraphNodeName, NodeSpec> = {
  load_context: { label: "Load context", column: 0, row: 2 },
  guard_in: { label: "Guard", column: 1, row: 2 },
  route: { label: "Route", column: 2, row: 2 },
  respond_direct: { label: "Direct answer", column: 3, row: 0 },
  plan: { label: "Plan", column: 3, row: 1 },
  specialist: { label: "Specialist", column: 4, row: 2 },
  knowledge: { label: "Knowledge", column: 4, row: 3 },
  synthesize: { label: "Synthesize", column: 5, row: 2 },
  verify: { label: "Verify", column: 6, row: 2 },
  stage_proposals: { label: "Stage proposals", column: 6, row: 4 },
  approval_gate: { label: "Approval gate", column: 5, row: 4 },
  execute: { label: "Execute", column: 4, row: 4 },
  confirm: { label: "Confirm", column: 3, row: 4 },
  degraded: { label: "Degraded mode", column: 2, row: 3 },
  refuse_safely: { label: "Refuse safely", column: 1, row: 3 },
};

export const GRAPH_NODES = Object.keys(NODE_SPECS) as GraphNodeName[];

/** The steps a plan fans out to, once per task: drawn as a stack, one card per task. */
export const TASK_NODES: ReadonlySet<GraphNodeName> = new Set(["specialist", "knowledge"]);

export interface EdgeSpec {
  source: GraphNodeName;
  target: GraphNodeName;
  /** The side of the source the line leaves from; the right unless said. */
  from?: Side;
  /** The side of the target the line arrives at; the left unless said. */
  to?: Side;
}

/**
 * Every edge the API's graph can take, conditional ones included. The graph's
 * end is not drawn: a step with no edge out ends the run. Only the approval
 * gate leads to execute.
 */
export const GRAPH_EDGES: readonly EdgeSpec[] = [
  { source: "load_context", target: "guard_in" },
  { source: "guard_in", target: "route" },
  { source: "guard_in", target: "refuse_safely", from: "bottom", to: "top" },
  { source: "route", target: "respond_direct" },
  { source: "route", target: "plan" },
  { source: "route", target: "specialist" },
  { source: "route", target: "knowledge" },
  { source: "route", target: "degraded", from: "bottom", to: "top" },
  { source: "plan", target: "specialist" },
  { source: "plan", target: "knowledge" },
  // A plan with no task the asker may run goes straight to the answer.
  { source: "plan", target: "synthesize" },
  { source: "specialist", target: "synthesize" },
  { source: "knowledge", target: "synthesize" },
  { source: "respond_direct", target: "verify", to: "top" },
  { source: "synthesize", target: "verify" },
  { source: "verify", target: "stage_proposals", from: "bottom", to: "top" },
  { source: "stage_proposals", target: "approval_gate", from: "left", to: "right" },
  { source: "approval_gate", target: "execute", from: "left", to: "right" },
  // Nothing approved: the gate goes on to confirm, under execute rather than through it.
  { source: "approval_gate", target: "confirm", from: "bottom", to: "bottom" },
  { source: "execute", target: "confirm", from: "left", to: "right" },
];

/** The graph as a set of "source->target" pairs, the form the API's graph is compared in. */
export function edgePairs(edges: readonly { source: string; target: string }[]): Set<string> {
  return new Set(edges.map((edge) => `${edge.source}->${edge.target}`));
}

/* Ranks: the longest path from the first step. Every edge climbs at least one rank. */

function predecessorsOf(node: GraphNodeName): GraphNodeName[] {
  return GRAPH_EDGES.filter((edge) => edge.target === node).map((edge) => edge.source);
}

function computeRanks(): Record<GraphNodeName, number> {
  const ranks = {} as Record<GraphNodeName, number>;
  const rankOf = (node: GraphNodeName): number => {
    if (ranks[node] === undefined) {
      ranks[node] = Math.max(-1, ...predecessorsOf(node).map(rankOf)) + 1;
    }
    return ranks[node];
  };
  GRAPH_NODES.forEach(rankOf);
  return ranks;
}

/** How far into the graph each step sits; once a run reaches a rank, the steps below it are behind it. */
export const RANKS = computeRanks();

/** Whether `ancestor` leads to `node` along the graph's edges. */
function leadsTo(ancestor: GraphNodeName, node: GraphNodeName): boolean {
  const seen = new Set<GraphNodeName>();
  const stack = [ancestor];
  while (stack.length > 0) {
    const current = stack.pop()!;
    for (const edge of GRAPH_EDGES) {
      if (edge.source === current && !seen.has(edge.target)) {
        if (edge.target === node) {
          return true;
        }
        seen.add(edge.target);
        stack.push(edge.target);
      }
    }
  }
  return false;
}

/* Layout */

export interface GraphGeometry {
  nodeWidth: number;
  nodeHeight: number;
  columnPitch: number;
  rowPitch: number;
  /** How far each further card of a stack sits right of and below the one before. */
  stackOffset: number;
}

/** The full graph has cards with names; the mini graph has round marks only (its list says the names). */
export const GEOMETRY: Record<GraphVariant, GraphGeometry> = {
  full: { nodeWidth: 152, nodeHeight: 48, columnPitch: 200, rowPitch: 80, stackOffset: 8 },
  mini: { nodeWidth: 28, nodeHeight: 28, columnPitch: 56, rowPitch: 42, stackOffset: 5 },
};

/** The most tasks a plan has, and so the deepest a stack goes. */
export const MAX_TASKS = 3;

const COLUMNS = Math.max(...GRAPH_NODES.map((node) => NODE_SPECS[node].column)) + 1;
const ROWS = Math.max(...GRAPH_NODES.map((node) => NODE_SPECS[node].row)) + 1;

/** The top-left corner of a step's card: its grid place, moved along for each card of a stack before it. */
export function stepPosition(step: { node: GraphNodeName; stack: number }, variant: GraphVariant): { x: number; y: number } {
  const geometry = GEOMETRY[variant];
  const spec = NODE_SPECS[step.node];
  const offset = Math.min(step.stack, MAX_TASKS - 1) * geometry.stackOffset;
  return { x: spec.column * geometry.columnPitch + offset, y: spec.row * geometry.rowPitch + offset };
}

/** The space the whole graph takes, deepest stacks included. */
export function graphSize(variant: GraphVariant): { width: number; height: number } {
  const geometry = GEOMETRY[variant];
  const stack = (MAX_TASKS - 1) * geometry.stackOffset;
  return {
    width: (COLUMNS - 1) * geometry.columnPitch + geometry.nodeWidth + stack,
    height: (ROWS - 1) * geometry.rowPitch + geometry.nodeHeight + stack,
  };
}

/* States from events */

export interface GraphStep {
  /** The step's name, or "<step>:<task id>" for a task of a plan. */
  id: string;
  node: GraphNodeName;
  taskId: string | null;
  specialist: SpecialistName | null;
  /** The card's place in its stack: 0 for the first task, or for a step that is not a task. */
  stack: number;
  state: StepState;
  /** How long it took, once done. */
  ms: number | null;
}

export type EdgeState = "idle" | "taken" | "active";

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  from: Side;
  to: Side;
  /** "taken": the run went this way; "active": it is going this way now. */
  state: EdgeState;
}

export interface GraphView {
  steps: GraphStep[];
  edges: GraphEdge[];
  phase: RunPhase;
}

interface Tracked {
  node: GraphNodeName;
  taskId: string | null;
  specialist: SpecialistName | null;
  /** The event that first started it. */
  firstSeq: number;
  open: boolean;
  done: boolean;
  ms: number | null;
}

function stepKey(node: GraphNodeName, taskId: string | null | undefined): string {
  return TASK_NODES.has(node) && taskId ? `${node}:${taskId}` : node;
}

const PHASE_OF: Partial<Record<RunEvent["type"], RunPhase>> = {
  "run.queued": "queued",
  "run.started": "running",
  "approval.required": "waiting",
  "run.interrupted": "interrupted",
  "run.completed": "completed",
  "run.failed": "failed",
  "run.cancelled": "cancelled",
};

/** Folds the run's events (in order; repeats ignored) into what each step did and where the run stands. */
function foldEvents(events: readonly RunEvent[]): { tracked: Map<string, Tracked>; phase: RunPhase } {
  const tracked = new Map<string, Tracked>();
  let phase: RunPhase = "queued";
  let lastSeq = 0;
  for (const event of events) {
    if (event.seq <= lastSeq) {
      continue;
    }
    lastSeq = event.seq;
    phase = PHASE_OF[event.type] ?? phase;
    if (event.type === "run.started" && event.resumed) {
      // A step cut short starts again from its beginning when the run resumes.
      tracked.forEach((step) => (step.open = false));
    }
    if (event.type === "node.started" || event.type === "node.completed") {
      const key = stepKey(event.node, event.task_id);
      const step = tracked.get(key) ?? {
        node: event.node,
        taskId: TASK_NODES.has(event.node) ? (event.task_id ?? null) : null,
        specialist: null,
        firstSeq: event.seq,
        open: false,
        done: false,
        ms: null,
      };
      if (event.type === "node.started") {
        step.open = true;
        step.done = false;
        step.specialist = event.specialist ?? step.specialist;
      } else {
        step.open = false;
        step.done = true;
        step.ms = event.ms;
      }
      tracked.set(key, step);
    }
  }
  return { tracked, phase };
}

const ENDED: ReadonlySet<RunPhase> = new Set(["completed", "failed", "cancelled"]);

/** What a step still open means, given where the run stands. */
const OPEN_STATE: Record<RunPhase, StepState> = {
  queued: "running",
  running: "running",
  waiting: "waiting",
  interrupted: "waiting",
  completed: "done",
  failed: "failed",
  cancelled: "skipped",
};

/**
 * The graph as a run's events leave it: every step with its state (a plan's
 * tasks as a stack of their own steps), and every edge, marked where the run
 * went. A step the run can no longer reach (it has gone past its rank, or it
 * has ended) is skipped.
 */
export function graphView(events: readonly RunEvent[]): GraphView {
  const { tracked, phase } = foldEvents(events);
  const ended = ENDED.has(phase);
  const reached = Math.max(-1, ...[...tracked.values()].filter((step) => step.open || step.done).map((step) => RANKS[step.node]));

  const steps = GRAPH_NODES.flatMap((node): GraphStep[] => {
    const runs = [...tracked.entries()].filter(([, step]) => step.node === node).sort(([, a], [, b]) => a.firstSeq - b.firstSeq);
    if (runs.length === 0) {
      const state = ended || reached > RANKS[node] ? "skipped" : "idle";
      return [{ id: node, node, taskId: null, specialist: null, stack: 0, state, ms: null }];
    }
    return runs.map(([id, step], stack) => ({
      id,
      node,
      taskId: step.taskId,
      specialist: step.specialist,
      stack,
      state: step.open ? OPEN_STATE[phase] : step.done ? "done" : ended || reached > RANKS[node] ? "skipped" : "idle",
      ms: step.ms,
    }));
  });
  return { steps, edges: edgesOf(steps), phase };
}

function wasReached(step: GraphStep): boolean {
  return step.state === "done" || step.state === "running" || step.state === "waiting" || step.state === "failed";
}

/**
 * The edges between the steps drawn. An edge is the run's way into a step
 * when its source finished and no other finished way in comes after it: the
 * route leads to the plan, so a specialist the plan started was not reached
 * from the route directly, while a specialist and the knowledge search both
 * feed the synthesis.
 */
function edgesOf(steps: readonly GraphStep[]): GraphEdge[] {
  const doneNodes = new Set(steps.filter((step) => step.state === "done").map((step) => step.node));
  return GRAPH_EDGES.flatMap((edge) => {
    const sources = steps.filter((step) => step.node === edge.source);
    const targets = steps.filter((step) => step.node === edge.target);
    const later = predecessorsOf(edge.target).some((other) => other !== edge.source && doneNodes.has(other) && leadsTo(edge.source, other));
    return sources.flatMap((source) =>
      targets.map((target): GraphEdge => {
        const used = source.state === "done" && wasReached(target) && !later;
        return {
          id: `${source.id}->${target.id}`,
          source: source.id,
          target: target.id,
          from: edge.from ?? "right",
          to: edge.to ?? "left",
          state: !used ? "idle" : target.state === "done" ? "taken" : "active",
        };
      }),
    );
  });
}

/* Words */

const SPECIALIST_LABELS: Record<SpecialistName, string> = {
  people: "People specialist",
  time: "Time specialist",
  payroll: "Payroll specialist",
  recruiting: "Recruiting specialist",
  knowledge: "Knowledge",
  analytics: "Analytics specialist",
};

/** "Route", "Time specialist", "Knowledge". */
export function stepLabel(step: Pick<GraphStep, "node" | "specialist">): string {
  if (step.node === "specialist" && step.specialist) {
    return SPECIALIST_LABELS[step.specialist];
  }
  return NODE_SPECS[step.node].label;
}

/** "2" for a planned task "t2" (the plan numbers its tasks t1 to t3), or null for a step that is no task. */
export function taskNumber(taskId: string | null): string | null {
  if (taskId === null) {
    return null;
  }
  return /^t(\d+)$/.exec(taskId)?.[1] ?? taskId;
}

/** "task 2 of the plan" for a planned task, or null. */
export function taskText(taskId: string | null): string | null {
  const number = taskNumber(taskId);
  return number === null ? null : `task ${number} of the plan`;
}

const STATE_TEXT: Record<Exclude<StepState, "waiting">, string> = {
  idle: "not started",
  running: "running",
  done: "done",
  skipped: "skipped",
  failed: "failed",
};

/** A step's state in words: "done", "waiting for approval", "stopped, can be resumed". */
export function stateText(state: StepState, phase: RunPhase): string {
  if (state === "waiting") {
    return phase === "interrupted" ? "stopped, can be resumed" : "waiting for approval";
  }
  return STATE_TEXT[state];
}

/** "Time specialist, task 1 of the plan: done": a step as the graph's text list reads it. */
export function stepText(step: GraphStep, phase: RunPhase): string {
  const task = taskText(step.taskId);
  return `${stepLabel(step)}${task ? `, ${task}` : ""}: ${stateText(step.state, phase)}`;
}
