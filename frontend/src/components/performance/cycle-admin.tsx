"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { Lock, PenLine, Play, Plus } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { formatDate } from "@/lib/people/dates";
import { newestFirst } from "@/lib/performance/cycles";
import { CYCLE_KIND } from "@/lib/performance/labels";
import type { CycleView } from "@/lib/performance/types";
import { describeFailure, type ProblemMessage } from "@/lib/problem-messages";

import { FailureAlert } from "./failure-alert";
import { CycleStatusBadge } from "./status-badges";

interface CycleAdminProps {
  cycles: readonly CycleView[];
  /** Opens the new-cycle dialog; `trigger` takes focus back when it closes. */
  onNew: (trigger: HTMLElement) => void;
  /** Opens a draft cycle in the dialog. */
  onEdit: (cycle: CycleView, trigger: HTMLElement) => void;
  /** Starts loading the dialog before it is needed. */
  onPreloadDialog?: () => void;
  /** Starts a draft cycle; settles once the API has done it. */
  onActivate: (cycle: CycleView) => Promise<unknown>;
  /** Closes an active cycle; settles once the API has done it. */
  onCloseCycle: (cycle: CycleView) => Promise<unknown>;
}

type Action = "activate" | "close";

const CONFIRM: Record<Action, (cycle: CycleView) => { title: string; description: string; confirmLabel: string; pendingLabel: string }> = {
  activate: (cycle) => ({
    title: `Start ${cycle.name}?`,
    description: `Everyone active who joined by ${formatDate(cycle.endsOn)} gets a review, with their manager today as the reviewer. The dates cannot change after this.`,
    confirmLabel: "Start the cycle",
    pendingLabel: "Starting…",
  }),
  close: (cycle) => ({
    title: `Close ${cycle.name}?`,
    description: "Nobody can submit a self review or an assessment after this, and reviews still waiting stay unfinished.",
    confirmLabel: "Close the cycle",
    pendingLabel: "Closing…",
  }),
};

function headingId(cycle: CycleView): string {
  return `cycle-${cycle.id}-name`;
}

function DateItem({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="flex flex-col">
      <dt className="text-xs text-fg-muted">{term}</dt>
      <dd className="text-md text-fg tabular-nums">{children}</dd>
    </div>
  );
}

/** HR's list of review cycles, newest first, with the step each one is ready for. */
export function CycleAdmin({ cycles, onNew, onEdit, onPreloadDialog, onActivate, onCloseCycle }: CycleAdminProps) {
  const [confirming, setConfirming] = useState<{ cycle: CycleView; action: Action } | null>(null);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<ProblemMessage | null>(null);
  // The button a confirmation was opened from, and, once the action is done, its cycle.
  const trigger = useRef<HTMLElement | null>(null);
  const done = useRef<{ cycle: CycleView; trigger: HTMLElement | null } | null>(null);

  useEffect(() => {
    // A started or closed cycle loses the button the dialog gives focus back to;
    // when focus is lost that way, it goes to the cycle's heading instead.
    const finished = done.current;
    if (finished === null || confirming !== null) {
      return;
    }
    if (document.activeElement === null || document.activeElement === document.body) {
      document.getElementById(headingId(finished.cycle))?.focus();
    }
    if (!finished.trigger?.isConnected) {
      done.current = null;
    }
  });

  function ask(cycle: CycleView, action: Action, button: HTMLElement) {
    trigger.current = button;
    setConfirming({ cycle, action });
  }

  async function run() {
    if (confirming === null) {
      return;
    }
    setPending(true);
    setFailure(null);
    try {
      await (confirming.action === "activate" ? onActivate(confirming.cycle) : onCloseCycle(confirming.cycle));
      done.current = { cycle: confirming.cycle, trigger: trigger.current };
      setConfirming(null);
    } catch (error) {
      setFailure(describeFailure(error));
    } finally {
      setPending(false);
    }
  }

  const words = confirming ? CONFIRM[confirming.action](confirming.cycle) : null;
  return (
    <section aria-labelledby="cycles-heading" className="flex flex-col gap-5" data-testid="cycle-admin">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-1">
          <h2 id="cycles-heading" className="text-xl text-fg">
            Cycles
          </h2>
          <p className="text-md text-fg-muted">One per half year. Starting a cycle opens everyone&apos;s reviews; closing it stops submissions.</p>
        </div>
        <Button type="button" onClick={(event) => onNew(event.currentTarget)} onPointerEnter={onPreloadDialog} onFocus={onPreloadDialog}>
          <Plus aria-hidden />
          New cycle
        </Button>
      </div>

      {cycles.length === 0 ? (
        <p className="rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted">No review cycles yet. Create the first one.</p>
      ) : (
        <ul className="flex flex-col gap-grout">
          {newestFirst(cycles).map((cycle) => (
            <li key={cycle.id} className="glaze flex flex-col gap-4 rounded-card p-4 sm:p-5" data-testid="cycle" data-cycle-id={cycle.id}>
              <div className="flex flex-wrap items-center gap-3">
                <h3 id={headingId(cycle)} tabIndex={-1} className="text-lg text-fg">
                  {cycle.name}
                </h3>
                <CycleStatusBadge status={cycle.status} />
                <span className="text-sm text-fg-muted">{CYCLE_KIND[cycle.kind]}</span>
                <span className="ml-auto flex flex-wrap gap-2">
                  {cycle.status === "draft" && (
                    <>
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        onClick={(event) => onEdit(cycle, event.currentTarget)}
                        onPointerEnter={onPreloadDialog}
                        onFocus={onPreloadDialog}
                        aria-label={`Edit ${cycle.name}`}
                      >
                        <PenLine aria-hidden />
                        Edit
                      </Button>
                      <Button type="button" size="sm" aria-label={`Start ${cycle.name}`} onClick={(event) => ask(cycle, "activate", event.currentTarget)}>
                        <Play aria-hidden />
                        Start
                      </Button>
                    </>
                  )}
                  {cycle.status === "active" && (
                    <Button type="button" variant="secondary" size="sm" aria-label={`Close ${cycle.name}`} onClick={(event) => ask(cycle, "close", event.currentTarget)}>
                      <Lock aria-hidden />
                      Close
                    </Button>
                  )}
                </span>
              </div>
              <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <DateItem term="Starts">{formatDate(cycle.startsOn)}</DateItem>
                <DateItem term="Ends">{formatDate(cycle.endsOn)}</DateItem>
                <DateItem term="Self reviews due">{formatDate(cycle.selfDue)}</DateItem>
                <DateItem term="Manager reviews due">{formatDate(cycle.managerDue)}</DateItem>
              </dl>
            </li>
          ))}
        </ul>
      )}

      {confirming && words && (
        <ConfirmDialog
          title={words.title}
          description={words.description}
          confirmLabel={words.confirmLabel}
          pendingLabel={words.pendingLabel}
          cancelLabel="Not now"
          pending={pending}
          onConfirm={() => void run()}
          onCancel={() => {
            setConfirming(null);
            setFailure(null);
          }}
          alert={failure && <FailureAlert title={failure.title} detail={failure.detail} />}
        />
      )}
    </section>
  );
}
