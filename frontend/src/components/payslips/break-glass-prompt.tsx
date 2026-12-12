"use client";

import { useId, useState, type FormEvent } from "react";
import { LoaderCircle, ShieldAlert } from "lucide-react";

import { Button } from "@/components/ui/button";
import { FieldMessages, describedBy } from "@/components/ui/field-message";

/** The API's limits for a reason: 10 to 200 characters once spaces at the ends are trimmed. */
export const REASON_MIN = 10;
export const REASON_MAX = 200;

/** What is wrong with a reason, or null when it will do. */
export function reasonProblem(reason: string): string | null {
  const length = reason.trim().length;
  if (length < REASON_MIN) {
    return `Give a reason of at least ${REASON_MIN} characters. It is kept in the audit log.`;
  }
  return length > REASON_MAX ? `Keep the reason to ${REASON_MAX} characters.` : null;
}

interface BreakGlassPromptProps {
  /** What is private, in a sentence: "Payslips are private to each person and HR." */
  intro: string;
  submitLabel: string;
  pending: boolean;
  /** Why the read did not go through. */
  failure: string | null;
  onSubmit: (reason: string) => void;
}

/**
 * Admins do not see other people's payslips by default. They can read them
 * by giving a reason ("break glass"), which the API records in the audit log
 * with the read. The reason travels with the request only, never in the
 * address, so it cannot leak through history or a shared link.
 */
export function BreakGlassPrompt({ intro, submitLabel, pending, failure, onSubmit }: BreakGlassPromptProps) {
  const id = useId();
  const [reason, setReason] = useState("");
  const [checked, setChecked] = useState(false);
  const problem = reasonProblem(reason);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setChecked(true);
    if (problem === null && !pending) {
      onSubmit(reason.trim());
    }
  }

  const error = checked ? (problem ?? undefined) : undefined;
  return (
    <form noValidate onSubmit={submit} className="glaze flex max-w-2xl flex-col gap-4 rounded-card p-5 sm:p-6" data-testid="break-glass">
      <p className="flex items-start gap-2.5 text-md text-fg">
        <ShieldAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
        <span>{intro} As an admin you can read them with a reason, which is recorded in the audit log.</span>
      </p>
      <div className="flex flex-col gap-1.5">
        <label htmlFor={id} className="text-sm text-fg-muted">
          Why do you need them?
        </label>
        <textarea
          id={id}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          maxLength={REASON_MAX}
          rows={3}
          placeholder="For example: payroll correction ticket 4127, approved by finance"
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy(id, "hint", error)}
          className="w-full resize-y rounded-tile border border-grout-strong bg-surface-1 px-3 py-2 text-md text-fg placeholder:text-fg-muted aria-invalid:border-vermilion"
        />
        <FieldMessages id={id} hint={`${reason.trim().length} of at least ${REASON_MIN} characters`} error={error} />
      </div>
      {failure && (
        <p role="alert" className="text-md text-fg">
          {failure}
        </p>
      )}
      <Button type="submit" variant="secondary" className="w-fit" disabled={pending}>
        {pending ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <ShieldAlert aria-hidden />}
        {submitLabel}
      </Button>
    </form>
  );
}
