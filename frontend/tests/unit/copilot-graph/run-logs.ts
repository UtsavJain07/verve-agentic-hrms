import type { components } from "@/lib/api/schema";
import type { GraphNodeName, RunEvent, SpecialistName } from "@/lib/copilot/graph";

/*
 * Event logs of made-up runs, shaped like a run's stream: each event numbered
 * from 1 and stamped a little after the one before. The graph, the timeline
 * and the Inspector are tested against them.
 */

type Schemas = components["schemas"];
type CallInfo = Schemas["CallInfo"];
type ActionCard = Schemas["ActionCard"];

/** Monday 26 October 2026, 11:00 in Bengaluru: the made-up runs start here. */
export const RUN_START = Date.parse("2026-10-26T05:30:00Z");

export const RUN_ID = "0193a7c2-0000-7000-8000-0000000a0001";
export const ACTION_ID = "0193a7c2-0000-7000-8000-0000000a0101";

export function call(overrides: Partial<CallInfo> = {}): CallInfo {
  return {
    purpose: "route",
    model: "llama-3.1-8b-instant",
    prompt_id: "copilot.route",
    prompt_version: 3,
    tokens_in: 412,
    tokens_out: 38,
    ms: 140,
    cassette: "hit",
    ...overrides,
  };
}

export function leaveAction(overrides: Partial<ActionCard> = {}): ActionCard {
  return {
    id: ACTION_ID,
    ordinal: 1,
    tool: "request_leave",
    args: { leave_type: "CL", start_date: "2026-10-29", end_date: "2026-10-30", reason: "Family function" },
    summary: "Casual leave, Thu 29 Oct to Fri 30 Oct 2026 (2 days)",
    preview: {
      title: "Apply for casual leave",
      rows: [
        { label: "Dates", after: "Thu 29 Oct – Fri 30 Oct 2026" },
        { label: "Working days", after: "2" },
        { label: "Casual leave balance", before: "8", after: "6" },
      ],
      flags: [],
      notes: ["Rohan Kulkarni is also out on Fri 30 Oct."],
    },
    preview_sha256: "a".repeat(64),
    risk: "low",
    status: "proposed",
    editable: ["start_date", "end_date", "reason"],
    expires_at: "2026-10-27T05:30:00Z",
    result: null,
    error: null,
    ...overrides,
  };
}

interface StepOptions {
  taskId?: string;
  specialist?: SpecialistName;
  ms?: number;
  calls?: CallInfo[];
  outcome?: string;
}

/** Builds a run's events one after another, numbering and stamping them. */
export class RunLog {
  readonly events: RunEvent[] = [];
  private at = RUN_START;

  private push(event: Record<string, unknown> & { type: RunEvent["type"] }, afterMs = 20): this {
    this.at += afterMs;
    this.events.push({ ...event, seq: this.events.length + 1, ts: new Date(this.at).toISOString() } as RunEvent);
    return this;
  }

  queued(position = 0): this {
    return this.push({ type: "run.queued", position, wait_seconds: position * 10 }, 0);
  }

  started(resumed = false, afterMs = 20): this {
    return this.push({ type: "run.started", resumed, route: null }, afterMs);
  }

  open(node: GraphNodeName, options: StepOptions = {}): this {
    return this.push({ type: "node.started", node, task_id: options.taskId ?? null, specialist: options.specialist ?? null }, 5);
  }

  close(node: GraphNodeName, options: StepOptions = {}): this {
    const ms = options.ms ?? 40;
    return this.push({ type: "node.completed", node, task_id: options.taskId ?? null, ms, calls: options.calls ?? [], outcome: options.outcome ?? null, cached: false }, ms);
  }

  /** A step that starts and ends. */
  step(node: GraphNodeName, options: StepOptions = {}): this {
    return this.open(node, options).close(node, options);
  }

  tool(callId: string, tool: string, args: Record<string, unknown>, summary: string, taskId = "t1"): this {
    this.push({ type: "tool.called", call_id: callId, task_id: taskId, tool, args });
    return this.push({ type: "tool.returned", call_id: callId, ok: true, summary, error: null, ms: 30 }, 30);
  }

  sentence(index: number, text: string, citations: number[] = []): this {
    return this.push({ type: "answer.delta", index, text, citations });
  }

  approval(actions: ActionCard[] = [leaveAction()]): this {
    return this.push({ type: "approval.required", actions });
  }

  /** The asker takes a while to decide: the next event comes this much later. */
  wait(ms: number): this {
    this.at += ms;
    return this;
  }

  executed(): this {
    return this.push({ type: "action.executed", action_id: ACTION_ID, ok: true, code: "LV-0061", status: "pending", link: "/app/leave", error: null });
  }

  completed(outcome: Schemas["RunOutcome"] = "answered"): this {
    return this.push({
      type: "run.completed",
      outcome,
      usage: { calls: 3, tokens_in: 2100, tokens_out: 260, active_ms: 1800, budget_calls: 5, budget_tokens: 6000 },
      notices: [],
    });
  }

  failed(): this {
    return this.push({ type: "run.failed", code: "internal", message: "Something went wrong." });
  }

  cancelled(): this {
    return this.push({ type: "run.cancelled" });
  }

  interrupted(): this {
    return this.push({ type: "run.interrupted", reason: "lease_expired", resumable: true });
  }
}

/** The first steps of every run: its context, the guard and the router. */
export function routed(log = new RunLog()): RunLog {
  return log
    .queued()
    .started()
    .step("load_context", { ms: 12 })
    .step("guard_in", { ms: 3 })
    .step("route", { ms: 140, calls: [call()], outcome: "single" });
}

/** Priya's leave request, up to the approval card: one time specialist, then the gate. */
export function leaveRunWaiting(): RunLog {
  return routed()
    .open("specialist", { specialist: "time" })
    .tool("c1", "leave_balance", { leave_type: "casual" }, "Casual leave: 8 days left")
    .tool("c2", "request_leave", { leave_type: "casual", start_date: "2026-10-29", end_date: "2026-10-30" }, "Proposed: casual leave, 2 days")
    .close("specialist", { specialist: "time", ms: 300, calls: [call({ purpose: "specialist", prompt_id: "copilot.specialist", prompt_version: 2, ms: 260 })] })
    .step("synthesize", { ms: 420, calls: [call({ purpose: "synthesize", prompt_id: "copilot.synthesize", prompt_version: 4, model: "llama-3.3-70b-versatile", ms: 380 })] })
    .sentence(0, "I prepared a casual leave request for Thu 29 Oct to Fri 30 Oct [1].", [1])
    .step("verify", { ms: 25 })
    .step("stage_proposals", { ms: 18 })
    .open("approval_gate")
    .approval();
}

/** The same run, approved a minute later and carried out. */
export function leaveRunDone(): RunLog {
  return leaveRunWaiting()
    .wait(60_000)
    .started(true)
    .step("approval_gate", { ms: 6 })
    .open("execute")
    .executed()
    .close("execute", { ms: 55 })
    .step("confirm", { ms: 4 })
    .sentence(1, "LV-0061 is waiting for Arjun Mehta's approval.")
    .completed("executed");
}

/** Arjun's on-call question: a plan with two tasks, the time specialist and the knowledge search. */
export function onCallRun(): RunLog {
  return routed(new RunLog())
    .step("plan", { ms: 310, calls: [call({ purpose: "plan", prompt_id: "copilot.plan", prompt_version: 1, model: "llama-3.3-70b-versatile" })] })
    .open("specialist", { taskId: "t1", specialist: "time" })
    .open("knowledge", { taskId: "t2", specialist: "knowledge" })
    .close("knowledge", { taskId: "t2", ms: 90 })
    .close("specialist", { taskId: "t1", ms: 280 })
    .step("synthesize", { ms: 400 })
    .step("verify", { ms: 30 })
    .completed();
}
