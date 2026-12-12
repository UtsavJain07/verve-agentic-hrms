"use client";

import { useId, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, Calculator, CircleAlert, LoaderCircle, RotateCcw, Send, Stamp, type LucideIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { queryKeys } from "@/lib/api/query-keys";
import type { SaveAlert } from "@/lib/forms/save-failure";
import { isPreparer } from "@/lib/payroll/finalize";
import { anomalyOf, totalsOf } from "@/lib/payroll/map";
import { periodLabel } from "@/lib/payroll/period";
import { isOutOfDate } from "@/lib/payroll/problems";
import { anomaliesOptions, summaryOptions } from "@/lib/payroll/queries";
import { ACTION_ORDER, NEXT_ACTION, actionLabel, idleText, submitBlockedReason } from "@/lib/payroll/status";
import type { RunAction, RunView } from "@/lib/payroll/views";
import { describeFailure } from "@/lib/problem-messages";

import { useRunStep } from "./use-run-steps";

/* Dialogs load when first wanted; hovering or focusing their button fetches them early. */
const loadFinalize = () => import("./finalize-dialog");
const loadNote = () => import("./step-note-dialog");
const FinalizeDialog = dynamic(loadFinalize, { ssr: false });
const StepNoteDialog = dynamic(loadNote, { ssr: false });

function preload(action: RunAction): void {
  if (action === "finalize") {
    void loadFinalize();
  } else if (action === "submit_review" || action === "reopen") {
    void loadNote();
  }
}

const ICONS: Record<RunAction, LucideIcon> = {
  compute: Calculator,
  submit_review: Send,
  finalize: Stamp,
  reopen: RotateCcw,
  mark_paid: BadgeCheck,
};

/** What each step's success sounds like, for screen readers. */
const DONE: Record<RunAction, (label: string) => string> = {
  compute: (label) => `Computing ${label}.`,
  submit_review: (label) => `${label} is submitted for review.`,
  finalize: (label) => `${label} is finalized.`,
  reopen: (label) => `${label} is back in draft.`,
  mark_paid: (label) => `${label} is marked paid.`,
};

/** The dialog in front of a step: a confirmation (recompute, mark paid), a note (submit, reopen) or the finalize dialog. */
type Asking = "recompute" | "submit_review" | "reopen" | "mark_paid" | "finalize" | null;

/**
 * The run's next steps, as the API allows them for the signed-in person
 * (`allowed_actions`), each sent with the run's version. Submitting waits
 * while a high anomaly is open, and says so. Someone who prepared the run
 * still sees Finalize while it is in review: it explains the four-eyes rule
 * instead of finalizing.
 */
export function RunActions({ run, viewerId }: { run: RunView; viewerId: string }) {
  const queryClient = useQueryClient();
  const step = useRunStep();
  const blockedId = useId();
  const [asking, setAsking] = useState<Asking>(null);
  const [failure, setFailure] = useState<SaveAlert | null>(null);
  const [finalized, setFinalized] = useState(false);
  const [announcement, setAnnouncement] = useState("");
  const opener = useRef<HTMLButtonElement | null>(null);
  const label = periodLabel(run.period);
  const preparers = { computedBy: run.computedBy, submittedBy: run.submittedBy };

  const explainsFinalize = run.status === "in_review" && !run.actions.includes("finalize") && isPreparer(preparers, viewerId);
  const actions = ACTION_ORDER.filter((action) => run.actions.includes(action) || (action === "finalize" && explainsFinalize));
  const blocked = submitBlockedReason(run.openAnomalies.high);
  const finalizing = asking === "finalize";
  const summary = useQuery({ ...summaryOptions(run.id), enabled: finalizing });
  const anomalies = useQuery({ ...anomaliesOptions(run.id), enabled: finalizing });

  function take(action: RunAction, note: string | null = null, onDone?: () => void) {
    setFailure(null);
    step.mutate(
      { run, step: action, note },
      {
        onSuccess: () => {
          setAnnouncement(DONE[action](label));
          onDone?.();
        },
        onError: (error) => {
          setFailure(describeFailure(error));
          if (isOutOfDate(error)) {
            void queryClient.invalidateQueries({ queryKey: queryKeys.payroll.run(run.id) });
          }
        },
      },
    );
  }

  function press(action: RunAction, button: HTMLButtonElement) {
    if (step.isPending || (action === "submit_review" && blocked)) {
      return;
    }
    opener.current = button;
    setFailure(null);
    if (action === "compute") {
      if (run.status === "draft") {
        take("compute");
      } else {
        setAsking("recompute");
      }
      return;
    }
    setAsking(action);
  }

  function close() {
    setAsking(null);
    setFailure(null);
    setFinalized(false);
  }

  const failureText = failure && `${failure.title}. ${failure.detail}`;
  const failureAlert = failureText && (
    <p role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5 text-md text-fg">
      <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
      {failureText}
    </p>
  );

  return (
    <section aria-label="Run actions" className="flex flex-col gap-3" data-testid="run-actions">
      {actions.length === 0 ? (
        <p className="text-md text-fg-muted">{idleText(run.status)}</p>
      ) : (
        <div className="flex flex-wrap items-center gap-3">
          {actions.map((action) => {
            const Icon = ICONS[action];
            const waiting = step.isPending && step.variables.step === action;
            const held = action === "submit_review" && blocked !== null;
            return (
              <Button
                key={action}
                type="button"
                variant={NEXT_ACTION[run.status] === action ? "primary" : "secondary"}
                data-action={action}
                aria-disabled={held || undefined}
                aria-describedby={held ? blockedId : undefined}
                disabled={step.isPending}
                onPointerEnter={() => preload(action)}
                onFocus={() => preload(action)}
                onClick={(event) => press(action, event.currentTarget)}
                className="aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
              >
                {waiting ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Icon aria-hidden />}
                {actionLabel(action, run.status)}
              </Button>
            );
          })}
        </div>
      )}

      {blocked && actions.includes("submit_review") && (
        <p id={blockedId} className="flex items-start gap-2 text-sm text-fg" data-testid="submit-blocked">
          <CircleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0 text-vermilion" />
          {blocked}
        </p>
      )}

      {asking === null && failureAlert}

      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>

      {asking === "recompute" && (
        <ConfirmDialog
          title={`Recompute ${label}?`}
          description="Every payslip is worked out again from today's records. Anomalies that no longer apply are marked fixed; accepted ones stay accepted unless their numbers change."
          confirmLabel="Recompute"
          pendingLabel="Starting…"
          cancelLabel="Keep it as it is"
          pending={step.isPending}
          onConfirm={() => take("compute", null, close)}
          onCancel={close}
          alert={failureAlert}
        />
      )}

      {asking === "mark_paid" && (
        <ConfirmDialog
          title={`Mark ${label} paid?`}
          description="This records that the salaries have reached people's accounts. The run and its payslips stay as they are."
          confirmLabel="Mark paid"
          pendingLabel="Marking…"
          cancelLabel="Not yet"
          pending={step.isPending}
          onConfirm={() => take("mark_paid", null, close)}
          onCancel={close}
          alert={failureAlert}
        />
      )}

      {(asking === "submit_review" || asking === "reopen") && (
        <StepNoteDialog
          step={asking}
          period={run.period}
          pending={step.isPending}
          failure={failure}
          onSubmit={(note) => take(asking, note, close)}
          onClose={close}
          returnFocus={opener}
        />
      )}

      {finalizing && (
        <FinalizeDialog
          period={run.period}
          preparers={preparers}
          viewerId={viewerId}
          totals={summary.data ? totalsOf(summary.data) : null}
          anomalies={anomalies.data ? anomalies.data.map(anomalyOf) : null}
          pending={step.isPending}
          done={finalized}
          failure={failureText}
          onConfirm={() => take("finalize", null, () => setFinalized(true))}
          onClose={close}
          returnFocus={opener}
        />
      )}
    </section>
  );
}
