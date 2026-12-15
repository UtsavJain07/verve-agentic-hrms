"use client";

import { Suspense, useEffect, useEffectEvent, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, Inbox as InboxIcon, X } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import type { StampMark } from "@/components/verve/stamp";
import { queryKeys } from "@/lib/api/query-keys";
import type { Approval, Decision } from "@/lib/api/types";
import { bulkSummary, decisionFailure, failureFor, nextAfter, withLeaving, withoutApproval, type DecisionFailure, type LeavingCard } from "@/lib/approvals/decisions";
import { requestName, subjectOf } from "@/lib/approvals/format";
import { stepIndex } from "@/lib/approvals/keyboard";
import { approvalDetailOptions, inboxOptions } from "@/lib/approvals/queries";
import { decidesInBulk } from "@/lib/approvals/subjects";
import { describeFailure } from "@/lib/problem-messages";

import { ApprovalCard, type ExitWay } from "./approval-card";
import { ApprovalsSkeleton } from "./approvals-skeleton";
import { CardStack } from "./card-stack";
import { KeyboardHint } from "./keyboard-hint";
import type { PayrollApproval } from "./payroll-card-brief";
import { QueueList } from "./queue-list";
import { refreshAroundDecision, useBulkApprove, useDecide } from "./use-decisions";
import { useInboxKeyboard } from "./use-inbox-keyboard";

/** How long a decided card stays on top so its stamp can be seen. */
const STAMP_HOLD_MS = 700;

/* Approving a payroll run finalizes it, through the finalize dialog: loaded when first wanted. */
const FinalizeFromInbox = dynamic(() => import("./finalize-from-inbox"), { ssr: false });

function isPayroll(approval: Approval): approval is PayrollApproval {
  return approval.payroll_run != null;
}

/** The mark a decided card takes: approving a payroll run finalizes it. */
function markOf(card: Leaving): StampMark {
  return card.decision === "approve" && isPayroll(card.approval) ? "finalize" : card.decision;
}

/** A payroll approval in the finalize dialog: being confirmed, done (the stamp shows), or refused. */
interface Finalizing {
  approval: PayrollApproval;
  done: boolean;
  failure: string | null;
}

/** Why a decision did not go through, and where to look next, if anywhere. */
type InboxNotice = Pick<DecisionFailure, "message" | "link">;

interface Leaving extends LeavingCard {
  decision: Decision;
  /** The card to show once this one has gone. */
  next: string | null;
}

/**
 * The requests waiting for this person's decision, worked from a stack:
 * decide the one on top (buttons or A and R), move with J and K, or approve
 * several from the list. A decided card shows its stamp, then leaves and the
 * counter ticks down.
 */
export function Inbox({ active }: { active: boolean }) {
  const queryClient = useQueryClient();
  const inbox = useQuery(inboxOptions());
  const decide = useDecide();
  const bulk = useBulkApprove();
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [leaving, setLeaving] = useState<Leaving | null>(null);
  const [exitWay, setExitWay] = useState<ExitWay>("moved");
  const [notes, setNotes] = useState<Readonly<Record<string, string>>>({});
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [notice, setNotice] = useState<InboxNotice | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const [finalizing, setFinalizing] = useState<Finalizing | null>(null);

  const items = withLeaving(inbox.data?.items ?? [], leaving);
  const current = items.find((item) => item.id === currentId) ?? items[0] ?? null;
  const index = current ? items.indexOf(current) : -1;
  const busy = leaving !== null || decide.isPending || bulk.isPending;

  // The next card's brief loads in the background, so moving on shows it at once.
  const upNext = items[index + 1]?.id;
  useEffect(() => {
    if (upNext) {
      void queryClient.prefetchQuery(approvalDetailOptions(upNext));
    }
  }, [upNext, queryClient]);

  // Once the stamp has been seen, the card leaves and the inbox (and its counter) catch up.
  const finishLeaving = useEffectEvent((card: Leaving) => {
    setCurrentId(card.next);
    setLeaving(null);
    queryClient.setQueryData(inboxOptions().queryKey, (page) => withoutApproval(page, card.approval.id));
    void queryClient.invalidateQueries({ queryKey: queryKeys.approvals.inbox });
  });
  useEffect(() => {
    if (leaving === null) {
      return;
    }
    const timer = window.setTimeout(() => finishLeaving(leaving), STAMP_HOLD_MS);
    return () => window.clearTimeout(timer);
  }, [leaving]);

  function show(id: string) {
    setExitWay("moved");
    setCurrentId(id);
  }

  function decideOn(approval: Approval, decision: Decision) {
    if (busy) {
      return;
    }
    setNotice(null);
    if (decision === "approve" && isPayroll(approval)) {
      // A payroll run is never approved at once: the finalize dialog asks for the month first.
      setFinalizing({ approval, done: false, failure: null });
      return;
    }
    decide.mutate(
      { approval, decision, note: notes[approval.id] ?? "" },
      {
        onSuccess: () => {
          setExitWay("decided");
          setLeaving({ approval, index: items.indexOf(approval), decision, next: nextAfter(items, approval.id) });
          setAnnouncement(`${decision === "approve" ? "Approved" : "Rejected"} ${requestName(approval)}.`);
          void refreshAroundDecision(queryClient);
        },
        onError: (error) => {
          const failure = failureFor(error, approval);
          setNotice(failure);
          if (failure.kind !== "failed") {
            // Stale: the card reloads to the latest version. Gone: it leaves the inbox.
            void queryClient.invalidateQueries({ queryKey: queryKeys.approvals.all });
          }
        },
      },
    );
  }

  /** The month was typed and confirmed: the run's approval is approved, which finalizes the run. */
  function finalize(approval: PayrollApproval) {
    setFinalizing({ approval, done: false, failure: null });
    decide.mutate(
      { approval, decision: "approve", note: notes[approval.id] ?? "" },
      {
        onSuccess: () => {
          setFinalizing({ approval, done: true, failure: null });
          setAnnouncement(`Finalized: ${subjectOf(approval)}.`);
          void refreshAroundDecision(queryClient);
        },
        onError: (error) => {
          const failure = decisionFailure(error, approval.requested_by.name);
          setFinalizing({ approval, done: false, failure: failure.message });
          if (failure.kind !== "failed") {
            void queryClient.invalidateQueries({ queryKey: queryKeys.approvals.all });
          }
        },
      },
    );
  }

  /** The dialog closed: after a finalize (its stamp seen), the card takes the same mark and leaves. */
  function closeFinalize() {
    const closing = finalizing;
    setFinalizing(null);
    if (closing?.done) {
      setExitWay("decided");
      const index = Math.max(0, items.findIndex((item) => item.id === closing.approval.id));
      setLeaving({ approval: closing.approval, index, decision: "approve", next: nextAfter(items, closing.approval.id) });
    }
  }

  function approveSelected() {
    setNotice(null);
    bulk.mutate(
      items.filter((item) => selected.has(item.id) && decidesInBulk(item)),
      {
        onSuccess: (result) => {
          const approved = new Set(result.results.filter((item) => item.approval != null).map((item) => item.id));
          setExitWay("decided");
          setSelected(new Set());
          queryClient.setQueryData(inboxOptions().queryKey, (page) => page && { ...page, items: page.items.filter((item) => !approved.has(item.id)) });
          if (result.failed > 0) {
            setNotice({ message: bulkSummary(result) });
          } else {
            setAnnouncement(bulkSummary(result));
          }
        },
        onError: (error) => {
          const { title, detail } = describeFailure(error);
          setNotice({ message: `${title}. ${detail}` });
        },
      },
    );
  }

  useInboxKeyboard((command) => {
    if (current === null) {
      return;
    }
    if (command === "approve" || command === "reject") {
      decideOn(current, command);
      return;
    }
    const target = items[stepIndex(index, command, items.length)];
    if (!busy && target && target !== current) {
      show(target.id);
    }
  }, active && items.length > 0 && finalizing === null);

  if (inbox.isPending) {
    return <ApprovalsSkeleton withTabs={false} />;
  }
  if (inbox.isError) {
    return <InlineProblem error={inbox.error} onRetry={() => void inbox.refetch()} />;
  }

  return (
    <div className="flex flex-col gap-5">
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
      {notice && <Notice notice={notice} onDismiss={() => setNotice(null)} />}
      {current === null ? (
        <EmptyInbox />
      ) : (
        <>
          <KeyboardHint />
          <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_22rem] lg:items-start">
            <CardStack count={items.length} exitWay={exitWay}>
              <ApprovalCard
                key={current.id}
                approval={current}
                position={`Request ${index + 1} of ${items.length}`}
                note={notes[current.id] ?? ""}
                onNoteChange={(note) => setNotes((all) => ({ ...all, [current.id]: note }))}
                onDecide={(decision) => decideOn(current, decision)}
                pending={decide.isPending && decide.variables.approval.id === current.id ? decide.variables.decision : null}
                stamp={leaving?.approval.id === current.id ? markOf(leaving) : null}
              />
            </CardStack>
            <QueueList
              items={items}
              currentId={current.id}
              onShow={show}
              selected={selected}
              onSelectedChange={setSelected}
              onApproveSelected={approveSelected}
              approving={bulk.isPending}
              busy={busy}
            />
          </div>
        </>
      )}
      {finalizing && (
        <Suspense fallback={null}>
          <FinalizeFromInbox
            approval={finalizing.approval}
            pending={decide.isPending}
            done={finalizing.done}
            failure={finalizing.failure}
            onConfirm={() => finalize(finalizing.approval)}
            onClose={closeFinalize}
          />
        </Suspense>
      )}
    </div>
  );
}

/** Why a decision did not go through; it stays until dismissed or the next decision. */
function Notice({ notice, onDismiss }: { notice: InboxNotice; onDismiss: () => void }) {
  return (
    <div role="alert" className="flex items-start gap-3 rounded-tile border border-marigold/45 bg-marigold/12 px-4 py-3" data-testid="inbox-notice">
      <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
      <p className="flex-1 text-md text-fg">
        {notice.message}
        {notice.link && (
          <>
            {" "}
            <Link href={notice.link.href} className="font-medium underline underline-offset-4 hover:text-terracotta">
              {notice.link.label}
            </Link>
          </>
        )}
      </p>
      <Button type="button" variant="ghost" size="icon" className="-my-1.5 size-8" aria-label="Dismiss this message" onClick={onDismiss}>
        <X aria-hidden />
      </Button>
    </div>
  );
}

function EmptyInbox() {
  return (
    <div className="flex flex-col items-center gap-3 rounded-card border border-dashed border-grout-strong px-6 py-14 text-center" data-testid="inbox-empty">
      <InboxIcon aria-hidden className="size-8 text-fg-muted" />
      <h2 className="text-lg text-fg">Nothing waiting for you</h2>
      <p className="max-w-prose text-md text-fg-muted">
        Requests from your team, and actions Vera prepared at your request, appear here as they arrive, without reloading the page.
      </p>
    </div>
  );
}
