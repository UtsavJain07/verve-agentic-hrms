"use client";

import { useId, useState, type FormEvent } from "react";
import dynamic from "next/dynamic";
import { LoaderCircle, ShieldAlert } from "lucide-react";

import { Button } from "@/components/ui/button";
import { FieldMessages, describedBy } from "@/components/ui/field-message";
import type { Compensation } from "@/lib/api/types";

// Shown only after a read, so its code (and the money formatting) loads only then.
const CompensationHistory = dynamic(() => import("./compensation-table").then((module) => module.CompensationHistory));

/** The API wants a real reason: at least this many characters once spaces at the ends are trimmed. */
const MIN_REASON = 10;
const MAX_REASON = 200;

type Read = { kind: "idle" } | { kind: "reading" } | { kind: "shown"; revisions: Compensation[] } | { kind: "failed"; message: string };

/**
 * Admins do not see other people's pay by default. They can read it once by
 * giving a reason ("break glass"); the API writes the read and the reason to
 * the audit log, where HR can see it.
 */
export function BreakGlass({ employeeId, firstName }: { employeeId: string; firstName: string }) {
  const id = useId();
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | undefined>();
  const [read, setRead] = useState<Read>({ kind: "idle" });

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = reason.trim();
    if (trimmed.length < MIN_REASON) {
      setError(`Give a reason of at least ${MIN_REASON} characters. It is kept in the audit log.`);
      return;
    }
    setError(undefined);
    setRead({ kind: "reading" });
    try {
      // Fetch the request code and the pay table together, so the table is ready to show.
      const [{ readPayWithReason }] = await Promise.all([import("./break-glass-read"), import("./compensation-table")]);
      const result = await readPayWithReason(employeeId, trimmed);
      setRead(result.ok ? { kind: "shown", revisions: result.revisions } : { kind: "failed", message: result.message });
    } catch {
      // The module itself could not be downloaded: the connection dropped.
      setRead({ kind: "failed", message: "The browser could not reach Verve. Check your connection and try again." });
    }
  }

  if (read.kind === "shown") {
    return (
      <div className="flex flex-col gap-4">
        <p role="status" className="flex items-start gap-2.5 rounded-tile border border-marigold/45 bg-marigold/10 px-3 py-2.5 text-md text-fg">
          <ShieldAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
          This read was recorded in the audit log with your reason.
        </p>
        <CompensationHistory revisions={read.revisions} />
      </div>
    );
  }

  return (
    <form noValidate onSubmit={submit} className="flex flex-col gap-4">
      <p className="text-md text-fg-muted">
        {firstName}&apos;s pay is private. As an admin you can read it once with a reason, which is recorded in the audit log.
      </p>
      <div className="flex flex-col gap-1.5">
        <label htmlFor={id} className="text-sm text-fg-muted">
          Why do you need it?
        </label>
        <textarea
          id={id}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          maxLength={MAX_REASON}
          rows={3}
          placeholder="For example: payroll correction ticket 4127, approved by finance"
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy(id, "hint", error)}
          className="w-full resize-y rounded-tile border border-grout-strong bg-surface-1 px-3 py-2 text-md text-fg placeholder:text-fg-muted aria-invalid:border-vermilion"
        />
        <FieldMessages id={id} hint={`${reason.trim().length} of at least ${MIN_REASON} characters`} error={error} />
      </div>
      {read.kind === "failed" && (
        <p role="alert" className="text-md text-fg">
          {read.message}
        </p>
      )}
      <Button type="submit" variant="secondary" className="w-fit" disabled={read.kind === "reading"}>
        {read.kind === "reading" ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <ShieldAlert aria-hidden />}
        Read pay and record why
      </Button>
    </form>
  );
}
