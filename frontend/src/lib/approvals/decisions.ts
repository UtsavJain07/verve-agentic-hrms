import type { Approval, ApprovalsPage, BulkDecisionResult, BulkItemResult } from "@/lib/api/types";
import { describeFailure, describeProblem, isProblemOf } from "@/lib/problem-messages";

import { agentActionOf, conversationHref, mcpActionOf, type WithAgentAction, type WithMcpAction } from "./subjects";

/*
 * What happens to the inbox around a decision: which card shows next, how a
 * decided card stays in place until its stamp has been seen, and what a
 * failure means for the card.
 */

/** A card that was just decided: it keeps its place until its stamp has been seen. */
export interface LeavingCard {
  approval: Approval;
  index: number;
}

/** The inbox page without one approval, once its card has left. */
export function withoutApproval(page: ApprovalsPage | undefined, id: string): ApprovalsPage | undefined {
  return page && { ...page, items: page.items.filter((item) => item.id !== id) };
}

/**
 * The cards as shown: the server's list, with a just-decided card kept where
 * it was. A refetch may already have dropped it, and the card must not vanish
 * before its stamp has landed.
 */
export function withLeaving(items: Approval[], leaving: LeavingCard | null): Approval[] {
  if (leaving === null || items.some((item) => item.id === leaving.approval.id)) {
    return items;
  }
  const index = Math.min(leaving.index, items.length);
  return [...items.slice(0, index), leaving.approval, ...items.slice(index)];
}

/** The card to show once `leavingId` has left: the one that takes its place, else the one before it. */
export function nextAfter(items: Approval[], leavingId: string): string | null {
  const index = items.findIndex((item) => item.id === leavingId);
  const rest = items.filter((item) => item.id !== leavingId);
  if (rest.length === 0) {
    return null;
  }
  return rest[Math.min(Math.max(index, 0), rest.length - 1)]!.id;
}

/**
 * What a failed decision means. "stale": the request changed, so the card is
 * reloaded and decided again. "gone": it is no longer this person's to
 * decide, so it leaves the inbox. "failed": anything else; nothing changed.
 * A link, when there is one, is where to look next.
 */
export interface DecisionFailure {
  kind: "stale" | "gone" | "failed";
  message: string;
  link?: { href: string; label: string };
}

/** `what` names the request: "Priya Nair's request", "Vera's proposal". */
function failureOf(error: unknown, what: string): DecisionFailure {
  if (isProblemOf(error, "precondition-failed")) {
    return {
      kind: "stale",
      message: `${what} changed while you were reading it. The card now shows the latest version: check it and decide again.`,
    };
  }
  if (isProblemOf(error, "approval-decided") || isProblemOf(error, "not-found")) {
    return { kind: "gone", message: `${what} was already decided or withdrawn, so it has left your inbox.` };
  }
  if (isProblemOf(error, "approval-not-yours")) {
    return { kind: "gone", message: `${what} is no longer yours to decide, so it has left your inbox.` };
  }
  const { title, detail } = describeFailure(error);
  return { kind: "failed", message: `${title}. ${detail}` };
}

export function decisionFailure(error: unknown, requester: string): DecisionFailure {
  return failureOf(error, `${requester}'s request`);
}

/**
 * What a failed decision on one of Vera's proposals means: as for any
 * request, except that what it would do may have changed since Vera prepared
 * it (a teammate's new absence, a balance used meanwhile). Then nothing was
 * done, and the asker checks the new version in the conversation, where it
 * can also be edited.
 */
export function proposalFailure(error: unknown, conversationHref: string): DecisionFailure {
  if (isProblemOf(error, "preview-changed")) {
    return {
      kind: "stale",
      message: "Something changed since Vera prepared this, so nothing was done. Check it again in the conversation.",
      link: { href: conversationHref, label: "Open the conversation" },
    };
  }
  return failureOf(error, "Vera's proposal");
}

/**
 * What a failed decision on a change an editor asked for over MCP means: as
 * for any request, worded by the token it came through (the asker is the
 * person deciding, so their own name would read oddly), except that what it
 * would do may have changed since it was asked. Then nothing was done, and
 * the editor can ask again.
 */
export function mcpActionFailure(error: unknown, tokenName: string): DecisionFailure {
  if (isProblemOf(error, "preview-changed")) {
    return {
      kind: "stale",
      message: "The details changed since your editor asked for this, so nothing was done. Check the new details, then decide again.",
    };
  }
  return failureOf(error, `The change asked through “${tokenName}”`);
}

/** Why deciding `approval` failed, worded for what it is: someone's request, a proposal of Vera's, or a change asked for over MCP. */
export function failureFor(
  error: unknown,
  approval: Pick<Approval, "kind" | "requested_by"> & WithAgentAction & WithMcpAction,
): DecisionFailure {
  const change = mcpActionOf(approval);
  if (change) {
    return mcpActionFailure(error, change.token_name);
  }
  const proposal = agentActionOf(approval);
  return proposal ? proposalFailure(error, conversationHref(proposal.thread_id)) : decisionFailure(error, approval.requested_by.name);
}

function requests(count: number): string {
  return `${count} ${count === 1 ? "request" : "requests"}`;
}

/** Why one item of a bulk decision failed, in plain words. */
function itemFailure(item: BulkItemResult): string {
  return describeProblem({ type: item.problem_type ?? "about:blank", title: "Not approved", status: item.status, detail: item.detail }).title;
}

/** "Approved 2 requests." and, when some failed, which reasons stopped them. */
export function bulkSummary(result: BulkDecisionResult): string {
  const approved = result.succeeded > 0 ? `Approved ${requests(result.succeeded)}.` : "";
  if (result.failed === 0) {
    return approved;
  }
  const reasons = [...new Set(result.results.filter((item) => item.approval == null).map(itemFailure))];
  return `${approved} ${requests(result.failed)} could not be approved: ${reasons.join("; ")}.`.trim();
}
