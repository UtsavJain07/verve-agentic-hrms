"use client";

import { useId, useRef, useState, type FormEvent, type RefObject } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQueries } from "@tanstack/react-query";
import { ArrowUpRight } from "lucide-react";

import { FormDialog } from "@/components/ui/form-dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { newIdempotencyKey } from "@/lib/api/request";
import type { PayrollRun } from "@/lib/api/types";
import type { SaveAlert } from "@/lib/forms/save-failure";
import { coverageOf, monthChoice, openPeriods } from "@/lib/payroll/new-run";
import { financialYearCode, periodLabel } from "@/lib/payroll/period";
import { rulesOptions } from "@/lib/payroll/queries";
import { describeFailure } from "@/lib/problem-messages";
import { cn } from "@/lib/utils";

import { useCreateRun } from "./use-run-steps";

interface NewRunDialogProps {
  /** The runs already listed, to tell which months have one. */
  runs: readonly PayrollRun[];
  /** Today in the company, from the API's clock; null while it loads. */
  today: string | null;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

const WHEN = ["This month", "Last month"];

const NOTHING_TO_START: SaveAlert = {
  title: "There is no month to start",
  detail: "This month and last month both have a run already, or no payroll rules cover them. Open a run from the list instead.",
};

/**
 * Starting a run: this month or the last, each only once and only with
 * payroll rules for its year. A month that cannot be chosen says why. The
 * new run opens straight away, ready to compute. Loaded when first opened.
 */
export default function NewRunDialog({ runs, today, onClose, returnFocus }: NewRunDialogProps) {
  const id = useId();
  const router = useRouter();
  const create = useCreateRun();
  const [picked, setPicked] = useState<string | null>(null);
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  // One key per month: sending the same month again is the same request; another month is a new one.
  const keys = useRef(new Map<string, string>());

  const periods = today ? openPeriods(today) : [];
  const years = [...new Set(periods.map(financialYearCode))];
  const rules = useQueries({ queries: years.map((fy) => rulesOptions(fy)) });
  const choices = periods.map((period) => monthChoice(period, runs, coverageOf(rules[years.indexOf(financialYearCode(period))]!)));
  const open = choices.filter((choice) => choice.reason === null);
  const chosen = open.find((choice) => choice.period === picked)?.period ?? open[0]?.period ?? null;

  function keyFor(period: string): string {
    let key = keys.current.get(period);
    if (key === undefined) {
      key = newIdempotencyKey();
      keys.current.set(period, key);
    }
    return key;
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (create.isPending) {
      return;
    }
    if (chosen === null) {
      setAlert(NOTHING_TO_START);
      return;
    }
    setAlert(null);
    create.mutate(
      { period: chosen, key: keyFor(chosen) },
      {
        onSuccess: (run) => {
          onClose();
          router.push(`/app/payroll/runs/${run.id}`);
        },
        onError: (error) => setAlert(describeFailure(error)),
      },
    );
  }

  return (
    <FormDialog
      eyebrow="Payroll"
      title="New run"
      description="A run works out the month's pay for everyone employed in it. Runs start for this month or the last one."
      submitLabel={chosen ? `Start the ${periodLabel(chosen)} run` : "Start the run"}
      pendingLabel="Starting…"
      pending={create.isPending}
      alert={alert}
      onSubmit={submit}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      {periods.length === 0 ? (
        <div role="status" className="flex flex-col gap-3">
          <span className="sr-only">Finding out which months are open</span>
          <Skeleton className="h-16" />
          <Skeleton className="h-16" />
        </div>
      ) : (
        <fieldset className="flex flex-col gap-3">
          <legend className="mb-1.5 text-sm text-fg-muted">Month</legend>
          {choices.map((choice, index) => {
            const blocked = choice.reason !== null;
            const reasonId = `${id}-${choice.period}`;
            return (
              <div
                key={choice.period}
                data-testid="run-month"
                data-period={choice.period}
                className={cn(
                  "flex flex-wrap items-center justify-between gap-3 rounded-tile border px-4 py-3",
                  blocked ? "border-grout bg-surface-1/60" : "border-grout-strong bg-surface-1 has-checked:border-terracotta has-checked:bg-terracotta/8",
                )}
              >
                <label className={cn("flex min-w-0 flex-1 items-start gap-3", blocked ? "cursor-default" : "cursor-pointer")}>
                  <input
                    type="radio"
                    name={`${id}-period`}
                    value={choice.period}
                    checked={chosen === choice.period}
                    disabled={blocked || create.isPending}
                    onChange={() => setPicked(choice.period)}
                    aria-describedby={blocked ? reasonId : undefined}
                    className="mt-1 size-4 shrink-0 accent-terracotta"
                  />
                  <span className="flex min-w-0 flex-col gap-0.5">
                    <span className={cn("text-md", blocked ? "text-fg-muted" : "text-fg")}>{periodLabel(choice.period)}</span>
                    <span className="text-sm text-fg-muted">{WHEN[index]}</span>
                    {blocked && (
                      <span id={reasonId} className="text-sm text-fg">
                        {choice.reason}
                      </span>
                    )}
                  </span>
                </label>
                {choice.existingId && (
                  <Link href={`/app/payroll/runs/${choice.existingId}`} className="inline-flex items-center gap-1 text-sm text-terracotta hover:underline">
                    {/* The visible words start the name, so speech input can say them; the month makes it unique. */}
                    Open it<span className="sr-only">: the {periodLabel(choice.period)} run</span>
                    <ArrowUpRight aria-hidden className="size-3.5" />
                  </Link>
                )}
              </div>
            );
          })}
        </fieldset>
      )}
    </FormDialog>
  );
}
