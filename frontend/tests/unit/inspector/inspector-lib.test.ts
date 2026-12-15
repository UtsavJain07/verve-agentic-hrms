import { describe, expect, it } from "vitest";

import type { RunEvent } from "@/lib/copilot/graph";
import {
  actionResultText,
  axisTicks,
  budgetText,
  cassetteText,
  checkpointText,
  formatDuration,
  inOrder,
  nodeWord,
  prettyJson,
  promptText,
  replaySchedule,
  runsHeading,
  stepCounts,
  stepTitle,
  timelineOf,
  toolCallsOf,
} from "@/lib/copilot/inspector";

import { ACTION_ID, call, leaveAction, leaveRunDone, leaveRunWaiting, onCallRun, routed } from "../copilot-graph/run-logs";

/** The same events on a clock that stands still, as in a replayed demo. */
function frozen(events: readonly RunEvent[]): RunEvent[] {
  return events.map((event) => ({ ...event, ts: "2026-10-26T05:30:00Z" }));
}

function barsOf(events: readonly RunEvent[]) {
  return timelineOf(events).bars.map((bar) => [bar.id, bar.state]);
}

describe("the events in order", () => {
  it("sorts them by number and keeps each once", () => {
    const events = routed().events;
    const shuffled = [events[3]!, events[0]!, events[3]!, events[1]!, events[2]!];
    expect(inOrder(shuffled).map((event) => event.seq)).toEqual([1, 2, 3, 4]);
  });
});

describe("the timeline", () => {
  it("has a bar per step, the gate twice, and the wait for the decision cut out", () => {
    const timeline = timelineOf(leaveRunDone().events);
    expect(timeline.realTime).toBe(true);
    expect(timeline.bars.map((bar) => bar.node)).toEqual([
      "load_context",
      "guard_in",
      "route",
      "specialist",
      "synthesize",
      "verify",
      "stage_proposals",
      "approval_gate",
      "approval_gate",
      "execute",
      "confirm",
    ]);
    const [waited, decided] = timeline.bars.filter((bar) => bar.node === "approval_gate");
    expect(waited!.state).toBe("waiting");
    expect(decided!.state).toBe("done");
    expect(timeline.breaks).toEqual([{ atMs: waited!.endMs, waitedMs: 60_020, kind: "approval" }]);
    // A minute of waiting is not a minute of work.
    expect(timeline.totalMs).toBeLessThan(5_000);
    expect(decided!.startMs).toBeGreaterThanOrEqual(waited!.endMs);
    expect(timeline.bars.find((bar) => bar.node === "specialist")!.label).toBe("Time specialist");
  });

  it("spans each bar from the step's start to its end", () => {
    const specialist = timelineOf(leaveRunDone().events).bars.find((bar) => bar.node === "specialist")!;
    // Two tool calls (50 ms each, with their events) and the step's own 300 ms.
    expect(specialist.endMs - specialist.startMs).toBe(400);
    expect(specialist.endedSeq).toBeGreaterThan(specialist.startedSeq);
  });

  it("overlaps a plan's tasks that ran side by side", () => {
    const bars = timelineOf(onCallRun().events).bars;
    const time = bars.find((bar) => bar.id.startsWith("specialist:t1"))!;
    const knowledge = bars.find((bar) => bar.id.startsWith("knowledge:t2"))!;
    expect(knowledge.startMs).toBeLessThan(time.endMs);
    expect(time.startMs).toBeLessThan(knowledge.endMs);
    expect([time.taskId, knowledge.taskId]).toEqual(["t1", "t2"]);
  });

  it("lays the steps end to end from their durations when the clock stood still", () => {
    const timeline = timelineOf(frozen(onCallRun().events));
    expect(timeline.realTime).toBe(false);
    const at = (id: string) => timeline.bars.find((bar) => bar.id.startsWith(id))!;
    expect([at("load_context").startMs, at("load_context").endMs]).toEqual([0, 12]);
    expect([at("guard_in").startMs, at("guard_in").endMs]).toEqual([12, 15]);
    expect([at("route").startMs, at("route").endMs]).toEqual([15, 155]);
    // Both tasks start when the plan ends, and still overlap.
    expect(at("specialist:t1").startMs).toBe(at("plan").endMs);
    expect(at("knowledge:t2").startMs).toBe(at("plan").endMs);
    expect(at("knowledge:t2").endMs).toBe(at("plan").endMs + 90);
    expect(at("synthesize").startMs).toBe(at("specialist:t1").endMs);
    expect(timeline.totalMs).toBe(at("verify").endMs);
  });

  it("shows a run still waiting for its decision with its gate waiting, and no pause yet", () => {
    const timeline = timelineOf(leaveRunWaiting().events);
    expect(timeline.bars.at(-1)).toMatchObject({ node: "approval_gate", state: "waiting", endedSeq: null });
    expect(timeline.breaks).toEqual([]);
  });

  it("marks the step a failure cut short", () => {
    expect(barsOf(routed().open("synthesize").failed().events).at(-1)).toEqual([expect.stringMatching(/^synthesize#/), "cut"]);
  });

  it("marks a stopped run's step, and the pause until it was resumed", () => {
    const log = routed().open("specialist", { specialist: "time" }).interrupted().wait(30_000).started(true).step("specialist", { specialist: "time" });
    const timeline = timelineOf(log.events);
    expect(timeline.bars.filter((bar) => bar.node === "specialist").map((bar) => bar.state)).toEqual(["waiting", "done"]);
    expect(timeline.breaks).toEqual([expect.objectContaining({ kind: "interrupted", waitedMs: 30_020 })]);
  });

  it("puts about six round marks on the axis", () => {
    expect(axisTicks(1_800)).toEqual([0, 500, 1_000, 1_500]);
    expect(axisTicks(60)).toEqual([0, 10, 20, 30, 40, 50, 60]);
    expect(axisTicks(1)).toEqual([0]);
  });
});

describe("durations", () => {
  it("are written in the unit that reads best", () => {
    expect(formatDuration(420)).toBe("420 ms");
    expect(formatDuration(1_800)).toBe("1.8 s");
    expect(formatDuration(60_000)).toBe("1 min");
    expect(formatDuration(125_000)).toBe("2 min 5 s");
    expect(formatDuration(3_600_000)).toBe("1 h");
    expect(formatDuration(5_460_000)).toBe("1 h 31 min");
  });
});

describe("tool calls", () => {
  it("keeps every call's input by its id", () => {
    const calls = toolCallsOf(leaveRunDone().events);
    expect(calls.get("c2")).toEqual({
      callId: "c2",
      taskId: "t1",
      tool: "request_leave",
      args: { leave_type: "casual", start_date: "2026-10-29", end_date: "2026-10-30" },
    });
    expect(prettyJson(calls.get("c1")!.args)).toBe('{\n  "leave_type": "casual"\n}');
  });
});

describe("the replay's schedule", () => {
  it("waits a beat before each step's event and never long, the decision's wait included", () => {
    const events = leaveRunDone().events;
    const delays = replaySchedule(events);
    expect(delays).toHaveLength(events.length);
    expect(delays[0]).toBe(0);
    events.forEach((event, index) => {
      expect(delays[index]).toBeLessThanOrEqual(1_200);
      if (event.type === "node.started" || event.type === "node.completed") {
        expect(delays[index]).toBeGreaterThanOrEqual(120);
      }
    });
    // The specialist's 300 ms show as 300 ms.
    const closing = events.findIndex((event) => event.type === "node.completed" && event.node === "specialist");
    expect(delays[closing]).toBe(300);
  });

  it("still paces the steps when the clock stood still", () => {
    const events = frozen(onCallRun().events);
    const delays = replaySchedule(events);
    const plan = events.findIndex((event) => event.type === "node.completed" && event.node === "plan");
    expect(delays[plan]).toBe(310);
    expect(Math.min(...delays.filter((_, index) => events[index]!.type.startsWith("node.")))).toBeGreaterThanOrEqual(120);
  });
});

describe("what the Inspector says about a run", () => {
  it("puts what it spent against its budget", () => {
    const usage = { calls: 1, tokens_in: 1000, tokens_out: 240, active_ms: 900, budget_calls: 8, budget_tokens: 6000 };
    expect(budgetText(usage)).toEqual({ calls: "1 of 8 model calls", tokens: "1,240 of 6,000 tokens" });
  });

  it("names a model call's prompt and how the recordings answered it", () => {
    const route = call();
    expect(promptText(route.prompt_id, route.prompt_version)).toBe("copilot.route, version 3");
    expect(promptText("copilot.plan", null)).toBe("copilot.plan");
    expect(promptText(null, null)).toBeNull();
    expect(cassetteText("hit")).toBe("Answered from a recording");
    expect(cassetteText("recorded")).toBe("Live, and recorded");
    expect(cassetteText("none")).toBe("Live");
    expect(cassetteText(null)).toBe("Live");
  });

  it("titles a step and counts what it did", () => {
    expect(stepTitle({ node: "specialist", specialist: "time", task_id: "t1" })).toBe("Time specialist, task 1 of the plan");
    expect(stepTitle({ node: "route", specialist: null, task_id: null })).toBe("Route");
    expect(stepCounts({ calls: [call()], tools: [], verdicts: [] })).toBe("1 model call");
    expect(stepCounts({ calls: [call(), call()], tools: [{ call_id: "c1", tool: "leave_balance", ok: true, summary: "8 days", ms: 3 }], verdicts: [] })).toBe(
      "2 model calls · 1 tool",
    );
    expect(stepCounts({})).toBe("");
  });

  it("says what came of a proposed action", () => {
    const done = { action_id: ACTION_ID, tool: "request_leave", ok: true, code: "LV-0061", approver: "Arjun Mehta" };
    expect(actionResultText(leaveAction({ result: done }))).toBe("LV-0061, waiting for Arjun Mehta");
    expect(actionResultText(leaveAction({ result: { ...done, ok: false, error: "The balance ran out meanwhile." } }))).toBe("The balance ran out meanwhile.");
    expect(actionResultText(leaveAction())).toBeNull();
  });

  it("names checkpoints by the step before and the steps after", () => {
    expect(checkpointText({ node: "route", next: ["plan"] })).toEqual({ after: "After Route", next: "Next: Plan" });
    expect(checkpointText({ node: "__start__", next: ["load_context"] })).toEqual({ after: "At the start", next: "Next: Load context" });
    expect(checkpointText({ node: "confirm", next: [] })).toEqual({ after: "After Confirm", next: "The run ended here" });
    expect(nodeWord("tools_node")).toBe("Tools node");
  });

  it("heads the runs list by whose runs it shows", () => {
    expect(runsHeading(null, false)).toBe("Your runs");
    expect(runsHeading(null, true)).toBe("Everyone's runs");
    expect(runsHeading("Arjun Mehta", true)).toBe("Arjun Mehta's runs");
  });
});
