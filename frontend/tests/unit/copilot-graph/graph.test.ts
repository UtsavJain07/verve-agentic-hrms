import { describe, expect, it } from "vitest";

import {
  GEOMETRY,
  GRAPH_EDGES,
  GRAPH_NODES,
  RANKS,
  edgePairs,
  graphSize,
  graphView,
  stepLabel,
  stepPosition,
  stepText,
  type GraphStep,
  type GraphView,
} from "@/lib/copilot/graph";

import { RunLog, leaveRunDone, leaveRunWaiting, onCallRun, routed } from "./run-logs";

function stateOf(view: GraphView, id: string): string | undefined {
  return view.steps.find((step) => step.id === id)?.state;
}

function edgeState(view: GraphView, id: string): string | undefined {
  return view.edges.find((edge) => edge.id === id)?.state;
}

describe("the graph's shape", () => {
  it("has every step once, and only the approval gate leads to execute", () => {
    expect(new Set(GRAPH_NODES).size).toBe(15);
    expect(GRAPH_EDGES.filter((edge) => edge.target === "execute").map((edge) => edge.source)).toEqual(["approval_gate"]);
    for (const edge of GRAPH_EDGES) {
      expect(GRAPH_NODES).toContain(edge.source);
      expect(GRAPH_NODES).toContain(edge.target);
    }
  });

  it("ranks the steps so that every edge climbs", () => {
    for (const edge of GRAPH_EDGES) {
      expect(RANKS[edge.target]).toBeGreaterThan(RANKS[edge.source]);
    }
    expect(RANKS.load_context).toBe(0);
    expect(RANKS.specialist).toBe(RANKS.knowledge);
    expect(RANKS.confirm).toBeGreaterThan(RANKS.execute);
  });

  it("compares with another graph as source->target pairs, the end left out", () => {
    const pairs = edgePairs(GRAPH_EDGES);
    expect(pairs.has("plan->specialist")).toBe(true);
    expect(pairs.size).toBe(GRAPH_EDGES.length);
  });

  it("puts no two steps in one place, and every stack inside the graph's size", () => {
    for (const variant of ["full", "mini"] as const) {
      const places = GRAPH_NODES.map((node) => stepPosition({ node, stack: 0 }, variant));
      expect(new Set(places.map((place) => `${place.x},${place.y}`)).size).toBe(GRAPH_NODES.length);
      const { width, height } = graphSize(variant);
      const geometry = GEOMETRY[variant];
      for (const node of GRAPH_NODES) {
        const deepest = stepPosition({ node, stack: 5 }, variant);
        expect(deepest.x + geometry.nodeWidth).toBeLessThanOrEqual(width);
        expect(deepest.y + geometry.nodeHeight).toBeLessThanOrEqual(height);
      }
    }
  });

  it("keeps a stack of three clear of the next row", () => {
    for (const variant of ["full", "mini"] as const) {
      const geometry = GEOMETRY[variant];
      const lowest = stepPosition({ node: "knowledge", stack: 2 }, variant);
      const below = stepPosition({ node: "execute", stack: 0 }, variant);
      expect(lowest.y + geometry.nodeHeight).toBeLessThan(below.y);
    }
  });
});

describe("a run's steps, from its events", () => {
  it("starts with every step idle", () => {
    const view = graphView([]);
    expect(view.phase).toBe("queued");
    expect(view.steps.every((step) => step.state === "idle")).toBe(true);
    expect(view.edges.every((edge) => edge.state === "idle")).toBe(true);
  });

  it("lights the step running and the edge into it, and skips the ways not taken", () => {
    const view = graphView(routed().open("specialist", { specialist: "time" }).events);
    expect(view.phase).toBe("running");
    expect(stateOf(view, "route")).toBe("done");
    expect(stateOf(view, "specialist")).toBe("running");
    expect(stepLabel(view.steps.find((step) => step.id === "specialist")!)).toBe("Time specialist");
    expect(edgeState(view, "route->specialist")).toBe("active");
    expect(edgeState(view, "guard_in->route")).toBe("taken");
    // The router chose: the plan, a direct answer and the paused mode are behind the run now.
    expect(stateOf(view, "plan")).toBe("skipped");
    expect(stateOf(view, "respond_direct")).toBe("skipped");
    expect(stateOf(view, "degraded")).toBe("skipped");
    expect(stateOf(view, "refuse_safely")).toBe("skipped");
    // Still ahead of it.
    expect(stateOf(view, "knowledge")).toBe("idle");
    expect(stateOf(view, "synthesize")).toBe("idle");
  });

  it("waits at the approval gate while the card waits for the asker", () => {
    const view = graphView(leaveRunWaiting().events);
    expect(view.phase).toBe("waiting");
    expect(stateOf(view, "approval_gate")).toBe("waiting");
    expect(edgeState(view, "stage_proposals->approval_gate")).toBe("active");
    expect(stateOf(view, "knowledge")).toBe("skipped");
    expect(stateOf(view, "execute")).toBe("idle");
    expect(stepText(view.steps.find((step) => step.id === "approval_gate")!, view.phase)).toBe("Approval gate: waiting for approval");
  });

  it("colours a finished run by outcome: its path done, every other step skipped", () => {
    const view = graphView(leaveRunDone().events);
    expect(view.phase).toBe("completed");
    const done = view.steps.filter((step) => step.state === "done").map((step) => step.node);
    expect(done).toEqual(["load_context", "guard_in", "route", "specialist", "synthesize", "verify", "stage_proposals", "approval_gate", "execute", "confirm"]);
    expect(view.steps.filter((step) => step.state !== "done").every((step) => step.state === "skipped")).toBe(true);
    expect(edgeState(view, "approval_gate->execute")).toBe("taken");
    expect(edgeState(view, "execute->confirm")).toBe("taken");
  });

  it("stacks a plan's tasks as their own steps, each reached from the plan", () => {
    const view = graphView(onCallRun().events);
    const tasks = view.steps.filter((step) => step.taskId !== null);
    expect(tasks.map((step) => [step.id, step.specialist, step.stack, step.state])).toEqual([
      ["specialist:t1", "time", 0, "done"],
      ["knowledge:t2", "knowledge", 0, "done"],
    ]);
    expect(edgeState(view, "plan->specialist:t1")).toBe("taken");
    expect(edgeState(view, "plan->knowledge:t2")).toBe("taken");
    // The route led to the plan, so it reached neither task directly.
    expect(edgeState(view, "route->specialist:t1")).toBe("idle");
    expect(edgeState(view, "route->knowledge:t2")).toBe("idle");
    // Both tasks feed the synthesis.
    expect(edgeState(view, "specialist:t1->synthesize")).toBe("taken");
    expect(edgeState(view, "knowledge:t2->synthesize")).toBe("taken");
    expect(tasks.map((step) => stepText(step, view.phase))).toEqual(["Time specialist, task 1 of the plan: done", "Knowledge, task 2 of the plan: done"]);
  });

  it("shows two tasks running at once while a plan's tasks overlap", () => {
    const log = routed().step("plan").open("specialist", { taskId: "t1", specialist: "time" }).open("knowledge", { taskId: "t2", specialist: "knowledge" });
    const view = graphView(log.events);
    expect(view.steps.filter((step) => step.state === "running").map((step) => step.id)).toEqual(["specialist:t1", "knowledge:t2"]);
  });

  it("puts a second task of the same specialist step on the stack", () => {
    const log = routed()
      .step("plan")
      .step("specialist", { taskId: "t1", specialist: "people" })
      .step("specialist", { taskId: "t2", specialist: "time" });
    const stack = graphView(log.events).steps.filter((step: GraphStep) => step.node === "specialist");
    expect(stack.map((step) => [step.id, step.stack])).toEqual([
      ["specialist:t1", 0],
      ["specialist:t2", 1],
    ]);
  });

  it("marks the step a failure cut short as failed", () => {
    const view = graphView(routed().open("specialist", { specialist: "payroll" }).failed().events);
    expect(view.phase).toBe("failed");
    expect(stateOf(view, "specialist")).toBe("failed");
    expect(stateOf(view, "synthesize")).toBe("skipped");
  });

  it("marks a step cut short by a cancel as skipped", () => {
    const view = graphView(routed().open("synthesize").cancelled().events);
    expect(stateOf(view, "synthesize")).toBe("skipped");
  });

  it("holds an interrupted run's step until it resumes, then runs it again", () => {
    const stopped = routed().open("specialist", { specialist: "time" }).interrupted();
    const view = graphView(stopped.events);
    expect(view.phase).toBe("interrupted");
    expect(stateOf(view, "specialist")).toBe("waiting");
    expect(stepText(view.steps.find((step) => step.id === "specialist")!, view.phase)).toBe("Time specialist: stopped, can be resumed");

    const resumed = graphView(stopped.started(true).events);
    expect(stateOf(resumed, "specialist")).toBe("idle");
    const again = graphView(stopped.open("specialist", { specialist: "time" }).events);
    expect(stateOf(again, "specialist")).toBe("running");
  });

  it("ignores an event it has seen already, as after a reconnect", () => {
    const events = routed().open("specialist").events;
    const repeated = [...events, events[events.length - 1]!, events[4]!];
    expect(graphView(repeated)).toEqual(graphView(events));
  });

  it("refuses safely straight after the guard", () => {
    const log = new RunLog().queued().started().step("load_context").step("guard_in").step("refuse_safely").completed("refused");
    const view = graphView(log.events);
    expect(stateOf(view, "refuse_safely")).toBe("done");
    expect(edgeState(view, "guard_in->refuse_safely")).toBe("taken");
    expect(stateOf(view, "route")).toBe("skipped");
  });
});
