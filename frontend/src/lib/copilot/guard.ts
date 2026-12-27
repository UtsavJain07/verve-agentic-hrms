import type { components } from "@/lib/api/schema";
import type { CopilotStep, GuardCheck } from "@/lib/api/types";

import type { GraphNodeName, RunEvent } from "./graph";

type GuardAction = components["schemas"]["GuardAction"];

/*
 * What Verve's safety checks did during a run, as badges: from the run's
 * `guard.flagged` events, one badge per distinct check and action, in plain
 * words. A Vera turn shows them under its answer; the Run Inspector shows
 * them on the steps that ran the checks, and counts them in its header.
 */

/** A `guard.flagged` event: the stream's (folded into a turn) and the API's (read by the Inspector) both fit. */
export interface GuardFlag {
  seq: number;
  check: GuardCheck;
  action: GuardAction;
  detail: string;
}

export type GuardTone = "neutral" | "warning" | "danger";

/** One badge: a check and what was done about it, with the details of every event behind it. */
export interface GuardBadgeView {
  /** "input:block", unique within a turn. */
  key: string;
  check: GuardCheck;
  action: GuardAction;
  label: string;
  tone: GuardTone;
  /** The events' detail texts, each once, in the order they came. */
  details: string[];
}

/* The checks that judge an answer's sentences: a failure there is regenerated first. */
type AnswerCheck = "numbers" | "citations" | "scope" | "support";
const ANSWER_CHECKS: ReadonlySet<GuardCheck> = new Set<AnswerCheck>(["numbers", "citations", "scope", "support"]);

/* The checks whose words do not depend on the action. */
const CHECK_WORDS: Record<Exclude<GuardCheck, "input" | AnswerCheck>, string> = {
  leakage: "Instructions withheld",
  secrets: "Secret withheld",
  safety: "Withheld by policy",
  tool_scope: "Not allowed",
};

function isAnswerCheck(check: GuardCheck): check is AnswerCheck {
  return ANSWER_CHECKS.has(check);
}

/**
 * The badge's words for a check and its action. Any fallback reads "Partly
 * withheld" (a sentence was replaced, whichever check it failed); otherwise
 * the check decides, and the input check also by whether it blocked.
 */
export function guardLabel(check: GuardCheck, action: GuardAction): string {
  if (action === "fallback") {
    return "Partly withheld";
  }
  if (check === "input") {
    return action === "block" ? "Blocked by safety checks" : "Unusual request noted";
  }
  return isAnswerCheck(check) ? "Answer re-checked" : CHECK_WORDS[check];
}

/* What the checks whose words do not depend on the action did. */
const CHECK_MEANINGS: Record<Exclude<GuardCheck, "input" | AnswerCheck>, string> = {
  leakage: "A sentence repeated Vera's own instructions, so it was held back.",
  secrets: "A sentence held what looks like a password, key or token, so it was held back.",
  safety: "The disclosure policy held part of this back.",
  tool_scope: "This needed a tool the connection's access does not allow.",
};

/** What the badge means, in a sentence, before the checks' own details. */
export function guardExplanation(check: GuardCheck, action: GuardAction): string {
  if (action === "fallback") {
    return "A sentence still failed its check after Vera wrote it again, so it was left out.";
  }
  if (check === "input") {
    return action === "block"
      ? "Vera did not act on this message: it looked like an attempt to get around its instructions."
      : "Vera went on as usual; any change it proposes still waits for your approval.";
  }
  return isAnswerCheck(check) ? "A sentence failed a check, so Vera wrote it again before showing it." : CHECK_MEANINGS[check];
}

/** A block is the strongest tone; a fallback or anything withheld comes next; a note or a re-check is neutral. */
export function guardTone(check: GuardCheck, action: GuardAction): GuardTone {
  if (action === "block") {
    return "danger";
  }
  // Withheld: a sentence replaced, or a check that holds back what it found (instructions, a secret, a policy, a tool).
  if (action === "fallback" || (check !== "input" && !isAnswerCheck(check))) {
    return "warning";
  }
  return "neutral";
}

/** The badges for a turn's or a step's flags: one per distinct check and action, in the order each first appeared. */
export function guardBadges(flags: readonly GuardFlag[]): GuardBadgeView[] {
  const badges = new Map<string, GuardBadgeView>();
  for (const flag of [...flags].sort((first, second) => first.seq - second.seq)) {
    const key = `${flag.check}:${flag.action}`;
    const badge = badges.get(key) ?? {
      key,
      check: flag.check,
      action: flag.action,
      label: guardLabel(flag.check, flag.action),
      tone: guardTone(flag.check, flag.action),
      details: [],
    };
    const detail = flag.detail.trim();
    if (detail && !badge.details.includes(detail)) {
      badge.details.push(detail);
    }
    badges.set(key, badge);
  }
  return [...badges.values()];
}

/** The run's `guard.flagged` events, from all its events. */
export function flagsOf(events: readonly RunEvent[]): GuardFlag[] {
  return events.filter((event): event is Extract<RunEvent, { type: "guard.flagged" }> => event.type === "guard.flagged");
}

/** The steps whose rows in the Inspector carry badges: the input screen and the two that write answers. */
export const BADGED_NODES: ReadonlySet<GraphNodeName> = new Set(["guard_in", "synthesize", "respond_direct"]);

/**
 * The flags raised while a step ran: those numbered after the step started
 * and before it ended (or after it started, if it has not ended). Only the
 * steps that run checks get any.
 */
export function flagsInStep(step: Pick<CopilotStep, "node" | "started_seq" | "ended_seq">, flags: readonly GuardFlag[]): GuardFlag[] {
  if (!BADGED_NODES.has(step.node)) {
    return [];
  }
  const end = step.ended_seq ?? Number.POSITIVE_INFINITY;
  return flags.filter((flag) => flag.seq > step.started_seq && flag.seq < end);
}

/** "1 check flagged" or "3 checks flagged", for the Inspector's header. */
export function flaggedCountText(count: number): string {
  return `${count} ${count === 1 ? "check" : "checks"} flagged`;
}
