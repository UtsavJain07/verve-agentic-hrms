import { describeFailure, isProblemOf } from "@/lib/problem-messages";
import { ProblemError } from "@/lib/problem";

import type { ActionDecision, DecisionKind } from "./actions";
import type { ActionCard, ActionStatus, RunEventOf } from "./events";

/*
 * The approval card's logic, apart from how it looks: where each proposed
 * change stands (from the stream, the run as the API reads it now, and the
 * decisions just sent), which stamp it wears, the batch of decisions to
 * send, and what a refused batch means for the card.
 */

/** A decision the asker has picked for one change, before it is sent. */
export interface Choice {
  decision: DecisionKind;
  /** The edited arguments, for an edit. */
  args?: Record<string, unknown>;
}

/**
 * Each change with where it stands now. The stream's card says "proposed";
 * an `action.executed` event says how carrying it out ended; the run read
 * again from the API knows the rest (rejected, expired, cancelled) and wins.
 */
export function withStatus(
  cards: readonly ActionCard[],
  executed: Readonly<Record<string, RunEventOf<"action.executed">>>,
  fresh: readonly ActionCard[] | undefined,
): ActionCard[] {
  return cards.map((card) => {
    const latest = fresh?.find((candidate) => candidate.id === card.id);
    if (latest && latest.status !== "proposed") {
      return { ...card, status: latest.status, result: latest.result ?? card.result, error: latest.error ?? card.error };
    }
    const done = executed[card.id];
    if (done) {
      const result = { action_id: card.id, tool: card.tool, ok: done.ok, code: done.code, status: done.status, link: done.link, error: done.error };
      return { ...card, status: done.ok ? "executed" : "failed", result: card.result ?? result, error: done.error ?? card.error };
    }
    return card;
  });
}

/** The stamp a change wears once decided: approved (carried out or not) or rejected; none otherwise. */
export function stampFor(status: ActionStatus): "approve" | "reject" | null {
  if (status === "approved" || status === "executed" || status === "failed") {
    return "approve";
  }
  return status === "rejected" ? "reject" : null;
}

/** The batch to send: one decision for every change still proposed, with the preview digest the asker saw. */
export function decisionBatch(cards: readonly ActionCard[], choices: Readonly<Record<string, Choice>>): ActionDecision[] | null {
  const proposed = cards.filter((card) => card.status === "proposed");
  if (proposed.length === 0 || proposed.some((card) => choices[card.id] === undefined)) {
    return null;
  }
  return proposed.map((card) => {
    const choice = choices[card.id]!;
    return {
      action_id: card.id,
      decision: choice.decision,
      preview_sha256: card.preview_sha256,
      ...(choice.decision === "edit" && choice.args ? { args: choice.args } : {}),
    };
  });
}

/**
 * What a refused batch means. "changed": a preview changed since the card
 * was shown; the new card arrives on the stream and the asker checks it
 * again. "invalid": an edit's arguments were refused; the messages go next to
 * the fields. "stale": the run moved on (decided elsewhere, cancelled,
 * expired, or gone); the card reads the run again. "failed": nothing changed.
 */
export type DecisionFailure =
  | { kind: "changed" }
  | { kind: "invalid"; error: ProblemError }
  | { kind: "stale"; title: string; detail: string }
  | { kind: "failed"; title: string; detail: string };

export function decisionFailure(error: unknown): DecisionFailure {
  if (isProblemOf(error, "preview-changed")) {
    return { kind: "changed" };
  }
  if (isProblemOf(error, "action-args-invalid") && error instanceof ProblemError) {
    return { kind: "invalid", error };
  }
  const { title, detail } = describeFailure(error);
  const status = error instanceof ProblemError ? error.problem.status : null;
  return status === 404 || status === 409 ? { kind: "stale", title, detail } : { kind: "failed", title, detail };
}

/** Said over a card whose preview changed: the words the asker sees before deciding again. */
export const PREVIEW_CHANGED_NOTICE = "Something changed since you looked. Check it again.";
