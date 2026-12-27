"use client";

import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { m, type Variants } from "motion/react";
import { Cable, Check, Clock3, LoaderCircle, X } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { TextAreaField } from "@/components/ui/text-area-field";
import { AgentMark } from "@/components/verve/agent-mark";
import { Stamp, type StampMark } from "@/components/verve/stamp";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { Approval, ApprovalDetail, Decision } from "@/lib/api/types";
import { PROPOSED_BY_VERA, deadlineText, reasonOf, subjectOf } from "@/lib/approvals/format";
import { approvalDetailOptions } from "@/lib/approvals/queries";
import {
  agentActionOf,
  agentActionSubjectOf,
  askedThroughToken,
  bankChangeSubjectOf,
  mcpActionOf,
  mcpActionSubjectOf,
  requisitionSubjectOf,
  rubricOf,
  rubricSubjectOf,
} from "@/lib/approvals/subjects";
import { useMinuteClock } from "@/lib/browser/use-minute-clock";
import { firstNameOf } from "@/lib/people/names";

import { AgentActionBrief } from "./agent-action-brief";
import { BankChangeBrief } from "./bank-change-brief";
import { ImpactBrief } from "./impact-brief";
import { McpActionBrief } from "./mcp-action-brief";
import { PayrollCardBrief } from "./payroll-card-brief";
import { RequisitionBrief } from "./requisition-brief";
import { RubricBrief } from "./rubric-brief";

/** How the card on top leaves: thrown off the stack once decided, or put back when moving on. */
export type ExitWay = "decided" | "moved";

/*
 * A new card rises from the stack behind it. A decided card is thrown off to
 * the side (above the next one, so the throw stays visible); a card you move
 * past sinks back. With reduced motion only the fades remain.
 */
const CARD_VARIANTS: Variants = {
  waiting: { opacity: 0, y: 18, scale: 0.96 },
  shown: { opacity: 1, y: 0, scale: 1, x: 0, rotate: 0 },
  gone: (way: ExitWay) =>
    way === "decided"
      ? { opacity: 0, x: "110%", rotate: 7, zIndex: 20, transition: { duration: 0.34, ease: [0.55, 0, 1, 0.45] } }
      : { opacity: 0, y: 18, scale: 0.96, transition: { duration: 0.16 } },
};

/** Room for a note: the API's limit. */
const NOTE_MAX = 500;

interface ApprovalCardProps {
  approval: Approval;
  /** "Request 1 of 3". */
  position: string;
  note: string;
  onNoteChange: (note: string) => void;
  onDecide: (decision: Decision) => void;
  /** The decision on its way to the API for this card, if any. */
  pending: Decision | null;
  /** The decision the API accepted: the stamp lands on the card ("finalize" for a payroll run). */
  stamp: StampMark | null;
}

/**
 * The request on top of the stack: who asks for what, what it would mean, and
 * the decision. A proposal of Vera's is the asker's own: Vera stands where the
 * requester would, and its preview is the brief. So is a change an editor's
 * agent asked for over MCP: the token it used stands there instead.
 */
export function ApprovalCard({ approval, position, note, onNoteChange, onDecide, pending, stamp }: ApprovalCardProps) {
  const detail = useQuery(approvalDetailOptions(approval.id));
  const due = deadlineText(approval, useMinuteClock());
  const requester = approval.requested_by;
  const proposal = agentActionOf(approval);
  const change = mcpActionOf(approval);
  const reason = reasonOf(approval);
  const locked = pending !== null || stamp !== null;
  // A proposal and a change over MCP are the asker's own: the note stays with the decision.
  const own = proposal !== null || change !== null;
  const headingId = `approval-${approval.id}`;

  return (
    <m.article
      tabIndex={-1}
      aria-labelledby={headingId}
      data-testid="approval-card"
      data-approval-id={approval.id}
      variants={CARD_VARIANTS}
      initial="waiting"
      animate="shown"
      exit="gone"
      className="glaze relative z-10 flex flex-col gap-5 rounded-card p-5 sm:p-6"
    >
      <header className="flex flex-wrap items-start justify-between gap-3">
        {change ? (
          <div className="flex min-w-0 items-center gap-3">
            <span aria-hidden className="grid size-10 shrink-0 place-items-center rounded-tile border border-terracotta/40 bg-terracotta/12">
              <Cable className="size-4 text-terracotta" />
            </span>
            <div className="flex min-w-0 flex-col">
              <h2 id={headingId} className="text-lg text-fg">
                {askedThroughToken(change.token_name)}
              </h2>
              <p className="text-sm text-fg-muted">An editor&apos;s agent asked for this as you. Only you can decide it.</p>
            </div>
          </div>
        ) : proposal ? (
          <div className="flex min-w-0 items-center gap-3">
            <span aria-hidden className="grid size-10 shrink-0 place-items-center rounded-tile border border-lapis/40 bg-lapis/12">
              <AgentMark className="size-4" />
            </span>
            <div className="flex min-w-0 flex-col">
              <h2 id={headingId} className="text-lg text-fg">
                {PROPOSED_BY_VERA}
              </h2>
              <p className="text-sm text-fg-muted">Only you can decide it.</p>
            </div>
          </div>
        ) : (
          <div className="flex min-w-0 items-center gap-3">
            <TileAvatar name={requester.name} color={requester.tile_color} />
            <div className="flex min-w-0 flex-col">
              <h2 id={headingId} className="text-lg text-fg">
                {requester.name}
              </h2>
              <p className="text-sm text-fg-muted">
                {requester.title}, {requester.department.name}
              </p>
            </div>
          </div>
        )}
        <div className="flex items-center gap-3">
          <span className="text-sm text-fg-muted">{position}</span>
          <Badge tone={due.overdue ? "danger" : "neutral"}>
            <Clock3 aria-hidden />
            {due.text}
          </Badge>
        </div>
      </header>

      <div className="flex flex-col gap-2">
        <p className="text-xl text-fg" data-testid="approval-subject">
          {subjectOf(approval)}
        </p>
        {reason && <p className="border-l-2 border-grout-strong pl-3 text-md text-fg-muted">“{reason}”</p>}
      </div>

      <BriefOf approval={approval} detail={detail} />

      <TextAreaField
        label={own ? "Note (optional)" : `Note to ${firstNameOf(requester.name, requester.preferred_name)} (optional)`}
        hint={own ? "Kept with your decision." : "Sent with your decision."}
        rows={2}
        maxLength={NOTE_MAX}
        value={note}
        onChange={(event) => onNoteChange(event.target.value)}
        disabled={locked}
      />

      <div className="flex flex-wrap justify-end gap-3">
        <Button type="button" variant="secondary" aria-keyshortcuts="R" disabled={locked} onClick={() => onDecide("reject")}>
          {pending === "reject" ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <X aria-hidden />}
          Reject
        </Button>
        <Button type="button" aria-keyshortcuts="A" disabled={locked} onClick={() => onDecide("approve")}>
          {pending === "approve" ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Check aria-hidden />}
          Approve
        </Button>
      </div>

      {stamp && <Stamp decision={stamp} />}
    </m.article>
  );
}

/**
 * What the request would mean: what Vera's proposal or an editor's agent's
 * change would do, a payroll
 * run's people, preparers and open anomalies (with HR's totals), a bank
 * change's new account, a job opening's role and openings, a screening
 * rubric's criteria, or a leave's impact brief once it has loaded.
 * Corrections to attendance have none.
 */
function BriefOf({ approval, detail }: { approval: Approval; detail: UseQueryResult<ApprovalDetail> }) {
  const { payroll_run: payrollRun, bank_change: bankChange, requisition } = approval;
  const proposal = agentActionOf(approval);
  if (proposal) {
    return <AgentActionBrief subject={agentActionSubjectOf(proposal)} />;
  }
  const change = mcpActionOf(approval);
  if (change) {
    return <McpActionBrief subject={mcpActionSubjectOf(change)} />;
  }
  if (payrollRun) {
    return <PayrollCardBrief approval={{ ...approval, payroll_run: payrollRun }} />;
  }
  if (bankChange) {
    const requester = approval.requested_by;
    return <BankChangeBrief subject={bankChangeSubjectOf(bankChange)} firstName={firstNameOf(requester.name, requester.preferred_name)} />;
  }
  if (requisition) {
    return <RequisitionBrief subject={requisitionSubjectOf(requisition)} />;
  }
  const rubric = rubricOf(approval);
  if (rubric) {
    return <RubricBrief subject={rubricSubjectOf(rubric)} />;
  }
  if (detail.isPending) {
    return <Skeleton className="h-64" />;
  }
  if (detail.isError) {
    return <InlineProblem error={detail.error} onRetry={() => void detail.refetch()} />;
  }
  return detail.data.impact ? <ImpactBrief impact={detail.data.impact} /> : null;
}
