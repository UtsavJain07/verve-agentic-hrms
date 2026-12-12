"use client";

import { useEffect, useEffectEvent, useRef, useState, type FormEvent, type RefObject } from "react";
import { CircleAlert, LoaderCircle, Stamp as StampIcon, UsersRound, X } from "lucide-react";
import { Dialog } from "radix-ui";

import { MotionProvider } from "@/components/motion/motion-provider";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { TextField } from "@/components/ui/text-field";
import { Stamp } from "@/components/verve/stamp";
import { RULE_TITLES } from "@/lib/payroll/anomalies";
import { confirmationText, confirmsPeriod, fourEyesSentence, isPreparer, stillOpen, type Preparers } from "@/lib/payroll/finalize";
import { periodLabel } from "@/lib/payroll/period";
import type { AnomalyView, RunTotals } from "@/lib/payroll/views";
import { cn } from "@/lib/utils";

import { RunTotalsList } from "./run-totals";
import { SeverityChip } from "./severity-chip";

/** How long the stamp stays in view before the dialog closes on its own. */
export const STAMP_HOLD_MS = 900;

/** The open anomalies listed by name; the rest are counted. */
const LISTED = 6;

export interface FinalizeDialogProps {
  period: string;
  preparers: Preparers;
  /** The signed-in user's id, so the rule can say "you"; null when not known. */
  viewerId: string | null;
  /** The run's totals; null while they load. */
  totals: RunTotals | null;
  /** The run's anomalies (the dialog lists the open ones); null while they load. */
  anomalies: readonly AnomalyView[] | null;
  pending: boolean;
  /** The run is finalized: the stamp lands, and the dialog closes on its own. */
  done: boolean;
  /** Why finalizing did not go through, in plain words. */
  failure: string | null;
  onConfirm: () => void;
  /** Closing is the parent's job: the dialog is mounted only while it is open. */
  onClose: () => void;
  /** Where focus returns after closing, usually the button that opened the dialog. */
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * The last step of a run, with a second pair of eyes. It states who prepared
 * the run (they may not finalize it), shows what goes out and which
 * anomalies are still open, and asks for the month to be typed. Then the
 * stamp lands. To someone who prepared the run it only explains the rule.
 */
export default function FinalizeDialog(props: FinalizeDialogProps) {
  return (
    <MotionProvider>
      <FinalizeDialogBody {...props} />
    </MotionProvider>
  );
}

function FinalizeDialogBody({ period, preparers, viewerId, totals, anomalies, pending, done, failure, onConfirm, onClose, returnFocus }: FinalizeDialogProps) {
  const [typed, setTyped] = useState("");
  const [checked, setChecked] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  const label = periodLabel(period);
  const allowed = !isPreparer(preparers, viewerId);
  const matches = confirmsPeriod(typed, period);
  const locked = pending || done;

  // Once the stamp has been seen, the dialog closes and focus goes back to where it came from.
  const finish = useEffectEvent(() => onClose());
  useEffect(() => {
    if (!done) {
      return;
    }
    const timer = window.setTimeout(() => finish(), STAMP_HOLD_MS);
    return () => window.clearTimeout(timer);
  }, [done]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setChecked(true);
    if (allowed && matches && !locked) {
      onConfirm();
    }
  }

  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open && !pending) {
          onClose();
        }
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-bg/70 backdrop-blur-sm data-[state=open]:animate-[fade-in_var(--transition-duration-ui)_ease-out]" />
        <Dialog.Content
          data-testid="finalize-dialog"
          onInteractOutside={(event) => event.preventDefault()}
          onOpenAutoFocus={(event) => {
            if (allowed && field.current) {
              event.preventDefault();
              field.current.focus();
            }
          }}
          onCloseAutoFocus={(event) => {
            if (returnFocus?.current) {
              event.preventDefault();
              returnFocus.current.focus();
            }
          }}
          className="enter-dialog fixed inset-x-0 top-[6dvh] z-50 mx-auto flex max-h-[88dvh] w-[min(36rem,calc(100vw-1rem))] flex-col overflow-hidden rounded-card border border-grout-strong bg-surface-2 shadow-glaze"
        >
          <form noValidate onSubmit={submit} className="flex min-h-0 flex-1 flex-col">
            <header className="flex items-start gap-4 border-b border-grout px-6 pt-6 pb-5">
              <div className="flex min-w-0 flex-1 flex-col gap-1">
                <p className="eyebrow">Payroll</p>
                <Dialog.Title className="text-2xl text-fg">Finalize {label}</Dialog.Title>
                <Dialog.Description className="text-md text-fg-muted">
                  {totals
                    ? `Finalizing releases ${totals.employees === 1 ? "1 payslip" : `${new Intl.NumberFormat("en-IN").format(totals.employees)} payslips`} and locks the run for good.`
                    : "Finalizing releases the payslips and locks the run for good."}
                </Dialog.Description>
              </div>
              <Dialog.Close asChild>
                <Button type="button" variant="ghost" size="icon" aria-label="Close" className="-mt-1 -mr-2" disabled={pending}>
                  <X aria-hidden />
                </Button>
              </Dialog.Close>
            </header>

            <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto overscroll-contain px-6 py-6">
              <p
                data-testid="four-eyes"
                className={cn(
                  "flex items-start gap-2.5 rounded-tile border px-3 py-2.5 text-md text-fg",
                  allowed ? "border-grout-strong bg-surface-1" : "border-marigold/45 bg-marigold/12",
                )}
              >
                <UsersRound aria-hidden className={cn("mt-0.5 size-4 shrink-0", allowed ? "text-fg-muted" : "text-marigold")} />
                <span>
                  {fourEyesSentence(preparers, viewerId)}
                  {allowed && viewerId !== null && " You did neither, so you can."}
                </span>
              </p>

              <section aria-labelledby="finalize-totals" className="flex flex-col gap-2">
                <h3 id="finalize-totals" className="text-base font-medium text-fg">
                  What goes out
                </h3>
                {totals ? <RunTotalsList totals={totals} /> : <Skeleton className="h-28" />}
              </section>

              <OpenAnomalies anomalies={anomalies} />

              {allowed && (
                <TextField
                  ref={field}
                  label={`Type ${confirmationText(period)} to confirm`}
                  hint="The month as written here, or as its number, such as 2026-10."
                  value={typed}
                  onChange={(event) => setTyped(event.target.value)}
                  error={checked && !matches ? `Type ${confirmationText(period)} to finalize this run.` : undefined}
                  autoComplete="off"
                  spellCheck={false}
                  disabled={locked}
                />
              )}
            </div>

            <footer className="flex flex-col gap-3 border-t border-grout px-6 py-4">
              {failure && (
                <p role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5 text-md text-fg">
                  <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
                  {failure}
                </p>
              )}
              <p aria-live="polite" className="sr-only">
                {done ? `${label} is finalized. Its payslips are out.` : ""}
              </p>
              <div className="flex justify-end gap-3">
                <Dialog.Close asChild>
                  <Button type="button" variant="secondary" disabled={pending}>
                    {allowed ? "Cancel" : "Close"}
                  </Button>
                </Dialog.Close>
                {allowed && (
                  <Button type="submit" disabled={locked}>
                    {pending ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <StampIcon aria-hidden />}
                    {pending ? "Finalizing…" : done ? "Finalized" : `Finalize ${label}`}
                  </Button>
                )}
              </div>
            </footer>
          </form>
          {done && <Stamp decision="finalize" />}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** The anomalies still open: medium and low ones go out with the run as they are. */
function OpenAnomalies({ anomalies }: { anomalies: readonly AnomalyView[] | null }) {
  if (anomalies === null) {
    return <Skeleton className="h-16" />;
  }
  const open = stillOpen(anomalies);
  return (
    <section aria-labelledby="finalize-anomalies" className="flex flex-col gap-2" data-testid="finalize-anomalies">
      <h3 id="finalize-anomalies" className="text-base font-medium text-fg">
        Still open
      </h3>
      {open.length === 0 ? (
        <p className="text-md text-fg-muted">
          {anomalies.length === 0 ? "No anomalies were raised." : "Nothing is open: every anomaly was fixed or accepted with a note."}
        </p>
      ) : (
        <>
          <p className="text-md text-fg-muted">
            {open.length === 1 ? "This anomaly goes out with the run as it is:" : `These ${open.length} anomalies go out with the run as they are:`}
          </p>
          <ul className="flex flex-col divide-y divide-grout rounded-tile border border-grout bg-surface-1">
            {open.slice(0, LISTED).map((anomaly) => (
              <li key={anomaly.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-sm">
                <SeverityChip severity={anomaly.severity} />
                <span className="text-fg">{RULE_TITLES[anomaly.rule]}</span>
                <span className="text-fg-muted">{anomaly.employee.name}</span>
              </li>
            ))}
          </ul>
          {open.length > LISTED && <p className="text-sm text-fg-muted">And {open.length - LISTED} more, listed on the run.</p>}
        </>
      )}
    </section>
  );
}
