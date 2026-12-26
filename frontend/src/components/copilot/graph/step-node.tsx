"use client";

import { Handle, Position, type Node, type NodeHandle, type NodeProps } from "@xyflow/react";
import {
  Ban,
  BookOpen,
  Briefcase,
  CalendarClock,
  ChartColumn,
  CheckCheck,
  ClipboardList,
  CloudOff,
  Layers,
  ListTree,
  MessageSquare,
  PenLine,
  Play,
  Shield,
  ShieldCheck,
  Split,
  Stamp,
  UserCog,
  Users,
  Wallet,
  type LucideIcon,
} from "lucide-react";

import { GEOMETRY, stepLabel, taskNumber, type GraphNodeName, type GraphStep, type GraphVariant, type RunPhase, type Side, type SpecialistName } from "@/lib/copilot/graph";
import { cn } from "@/lib/utils";

import styles from "./agent-graph.module.css";

export interface StepNodeData extends Record<string, unknown> {
  step: GraphStep;
  phase: RunPhase;
  variant: GraphVariant;
}

export type StepNode = Node<StepNodeData, "step">;

const NODE_ICONS: Record<GraphNodeName, LucideIcon> = {
  load_context: Layers,
  guard_in: Shield,
  route: Split,
  respond_direct: MessageSquare,
  plan: ListTree,
  specialist: UserCog,
  knowledge: BookOpen,
  synthesize: PenLine,
  verify: ShieldCheck,
  stage_proposals: ClipboardList,
  approval_gate: Stamp,
  execute: Play,
  confirm: CheckCheck,
  degraded: CloudOff,
  refuse_safely: Ban,
};

const SPECIALIST_ICONS: Record<SpecialistName, LucideIcon> = {
  people: Users,
  time: CalendarClock,
  payroll: Wallet,
  recruiting: Briefcase,
  knowledge: BookOpen,
  analytics: ChartColumn,
};

const POSITIONS: Record<Side, Position> = {
  left: Position.Left,
  right: Position.Right,
  top: Position.Top,
  bottom: Position.Bottom,
};

const SIDES = Object.keys(POSITIONS) as Side[];

/** Where a side's handle sits on a card of the given size: the middle of that side. */
function handlePoint(side: Side, width: number, height: number): { x: number; y: number } {
  switch (side) {
    case "left":
      return { x: 0, y: height / 2 - 0.5 };
    case "right":
      return { x: width - 1, y: height / 2 - 0.5 };
    case "top":
      return { x: width / 2 - 0.5, y: 0 };
    case "bottom":
      return { x: width / 2 - 0.5, y: height - 1 };
  }
}

/*
 * Every card has a line in and a line out on each side, at fixed points, so
 * React Flow can draw the lines at once without measuring a card first.
 */
export function stepHandles(variant: GraphVariant): NodeHandle[] {
  const { nodeWidth, nodeHeight } = GEOMETRY[variant];
  return SIDES.flatMap((side) =>
    (["source", "target"] as const).map((type) => ({
      id: `${type}-${side}`,
      type,
      position: POSITIONS[side],
      ...handlePoint(side, nodeWidth, nodeHeight),
      width: 1,
      height: 1,
    })),
  );
}

/* The lines attach to hidden points: nobody draws or moves lines on this graph. */
const HIDDEN_HANDLE = "!pointer-events-none !opacity-0";

const STATE_WORDS: Record<GraphStep["state"], string> = {
  idle: "Not started",
  running: "Running",
  done: "Done",
  skipped: "Skipped",
  failed: "Failed",
  waiting: "Waiting",
};

/** "280 ms" once done, "Stopped" for a run that can be resumed, else the state in a word. */
function stateWord(step: GraphStep, phase: RunPhase): string {
  if (step.state === "done" && step.ms !== null) {
    return `${step.ms.toLocaleString("en-IN")} ms`;
  }
  return step.state === "waiting" && phase === "interrupted" ? "Stopped" : STATE_WORDS[step.state];
}

/** "Task 1 · 280 ms", "Running": the card's second line. */
function detailOf(step: GraphStep, phase: RunPhase): string {
  const task = taskNumber(step.taskId);
  return task === null ? stateWord(step, phase) : `Task ${task} · ${stateWord(step, phase)}`;
}

/**
 * A step of the graph: in the full graph a card with its mark, its name and
 * its state or time; in the mini graph a round mark only. The state is drawn
 * in the border and the mark, and written in the graph's text list.
 */
export function StepNodeCard({ data }: NodeProps<StepNode>) {
  const { step, phase, variant } = data;
  // A specialist's mark says which one it is.
  const Icon = step.node === "specialist" && step.specialist ? SPECIALIST_ICONS[step.specialist] : NODE_ICONS[step.node];
  const handles = SIDES.flatMap((side) =>
    (["source", "target"] as const).map((type) => (
      <Handle key={`${type}-${side}`} id={`${type}-${side}`} type={type} position={POSITIONS[side]} isConnectable={false} className={HIDDEN_HANDLE} />
    )),
  );

  if (variant === "mini") {
    return (
      <div data-state={step.state} data-step={step.id} className={cn(styles.step, "grid size-full place-items-center rounded-full border-2")}>
        <Icon aria-hidden className={cn(styles.mark, "size-3.5")} strokeWidth={2.25} />
        {handles}
      </div>
    );
  }
  return (
    <div data-state={step.state} data-step={step.id} className={cn(styles.step, "flex size-full items-center gap-2.5 rounded-tile border-2 px-2.5 shadow-glaze")}>
      <Icon aria-hidden className={cn(styles.mark, "size-4 shrink-0")} />
      <div className="flex min-w-0 flex-col">
        <span className="truncate text-sm leading-tight font-medium text-fg">{stepLabel(step)}</span>
        <span className="truncate text-xs text-fg-muted tabular-nums">{detailOf(step, phase)}</span>
      </div>
      {handles}
    </div>
  );
}
