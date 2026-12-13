"use client";

import { useId, useState, type FormEvent } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { CircleAlert, CircleCheck, LoaderCircle, Send } from "lucide-react";

import { Button } from "@/components/ui/button";
import { FieldMessages, describedBy } from "@/components/ui/field-message";
import { TextAreaField } from "@/components/ui/text-area-field";
import { TextField } from "@/components/ui/text-field";
import {
  COVER_NOTE_MAX,
  RESUME_ACCEPT,
  applyOutcome,
  applyProblems,
  emptyApplyValues,
  firstProblemField,
  type ApplyAlert,
  type ApplyField,
  type ApplyProblems,
  type ApplyValues,
} from "@/lib/careers/apply";
import { sendApplication } from "@/lib/careers/send-application";

const RESUME_HINT = "A PDF or a Word document (.docx), up to 5 MB.";

function ResumeField({ error, onChange }: { error?: string; onChange: (file: File | null) => void }) {
  const id = useId();
  return (
    <div className="flex min-w-0 flex-col gap-1.5 sm:col-span-2">
      <label htmlFor={id} className="text-sm text-fg-muted">
        Resume
      </label>
      <input
        id={id}
        name="resume"
        type="file"
        accept={RESUME_ACCEPT}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(id, RESUME_HINT, error)}
        onChange={(event) => onChange(event.target.files?.[0] ?? null)}
        className="w-full cursor-pointer rounded-tile border border-grout-strong bg-surface-1 p-1.5 text-md text-fg-muted file:mr-3 file:cursor-pointer file:rounded-[7px] file:border file:border-grout-strong file:bg-surface-2 file:px-3 file:py-1.5 file:text-sm file:font-medium file:text-fg aria-invalid:border-vermilion"
      />
      <FieldMessages id={id} hint={RESUME_HINT} error={error} />
    </div>
  );
}

function ConsentField({ checked, error, onChange }: { checked: boolean; error?: string; onChange: (checked: boolean) => void }) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1.5 sm:col-span-2">
      <label className="flex cursor-pointer items-start gap-3 rounded-tile border border-grout bg-surface-1 p-3 transition-colors duration-hover has-checked:border-terracotta/50">
        <input
          id={id}
          name="consent"
          type="checkbox"
          checked={checked}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy(id, undefined, error)}
          onChange={(event) => onChange(event.target.checked)}
          className="mt-1 size-4 shrink-0 accent-terracotta"
        />
        <span className="text-md text-fg">I agree that the details and the resume I send here are kept to consider this application.</span>
      </label>
      <FieldMessages id={id} error={error} />
    </div>
  );
}

/**
 * A field people never see or reach: placed off screen, hidden from screen
 * readers and skipped by Tab. A bot that fills in every field fills this one
 * too, and the API quietly drops what it sends.
 */
function Honeypot({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const id = useId();
  return (
    <div aria-hidden="true" className="absolute top-0 -left-[10000px] size-px overflow-hidden">
      <label htmlFor={id}>Website</label>
      <input id={id} name="website" type="text" tabIndex={-1} autoComplete="off" value={value} onChange={(event) => onChange(event.target.value)} />
    </div>
  );
}

function SendAlert({ alert }: { alert: ApplyAlert }) {
  return (
    <div role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5">
      <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
      <p className="text-md text-fg">
        <span className="font-medium">{alert.title}.</span> {alert.detail}
      </p>
    </div>
  );
}

/** What the person sees once the application is in; it takes focus, so screen readers read it at once. */
function Received({ firstName }: { firstName: string }) {
  return (
    <div role="status" className="flex flex-col items-start gap-4 rounded-card border border-jade/40 bg-jade/10 px-5 py-6" data-testid="application-received">
      <h3 ref={(heading) => heading?.focus()} tabIndex={-1} className="flex items-center gap-2.5 text-xl text-fg outline-none">
        <CircleCheck aria-hidden className="size-5 shrink-0 text-jade" />
        Application received
      </h3>
      <p className="text-md text-fg-muted">Thank you, {firstName}. Your application for this job is in.</p>
      <Button asChild variant="secondary">
        <Link href="/careers">See the other open jobs</Link>
      </Button>
    </div>
  );
}

/** Moves focus to the form's control for `field`: every control is named after its field. */
function focusField(form: HTMLFormElement, field: ApplyField) {
  const control = form.elements.namedItem(field);
  if (control instanceof HTMLElement) {
    control.focus();
  }
}

/**
 * The application form of a job's page: names, email, office location,
 * resume, a cover note and consent, sent as one multipart request through
 * the web app's proxy. The browser's checks are hints that save a round
 * trip; the API checks everything again. Whatever it refuses is shown next
 * to the field concerned, or above the button, and what was typed is kept.
 * Loaded after the page, it reads the job's id from the address.
 */
export default function ApplyForm() {
  const { id: jobId } = useParams<{ id: string }>();
  const [values, setValues] = useState<ApplyValues>(emptyApplyValues);
  const [problems, setProblems] = useState<ApplyProblems>({});
  const [alert, setAlert] = useState<ApplyAlert | null>(null);
  const [sending, setSending] = useState(false);
  const [received, setReceived] = useState(false);

  function change<K extends keyof ApplyValues>(name: K, value: ApplyValues[K]) {
    setValues((current) => ({ ...current, [name]: value }));
    if (name in problems) {
      setProblems((current) => ({ ...current, [name]: undefined }));
    }
  }

  /** Shows each field's problem and moves focus to the first field concerned. */
  function showProblems(form: HTMLFormElement, found: ApplyProblems) {
    setProblems(found);
    const first = firstProblemField(found);
    if (first !== null) {
      focusField(form, first);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // Kept before the await: React clears currentTarget once the event has been handled.
    const form = event.currentTarget;
    if (sending) {
      return;
    }
    setAlert(null);
    const found = applyProblems(values);
    if (firstProblemField(found) !== null) {
      showProblems(form, found);
      return;
    }
    setProblems({});
    setSending(true);
    const outcome = applyOutcome(await sendApplication(jobId, values));
    setSending(false);
    if (outcome.kind === "received") {
      setReceived(true);
    } else if (outcome.kind === "invalid") {
      showProblems(form, outcome.problems);
      setAlert(outcome.alert);
    } else {
      setAlert(outcome.alert);
    }
  }

  if (received) {
    return <Received firstName={values.first_name.trim()} />;
  }

  return (
    <form noValidate onSubmit={(event) => void submit(event)} className="relative flex flex-col gap-6" data-testid="apply-form">
      <div className="grid gap-4 sm:grid-cols-2">
        <TextField
          label="First name"
          name="first_name"
          autoComplete="given-name"
          value={values.first_name}
          error={problems.first_name}
          onChange={(event) => change("first_name", event.target.value)}
        />
        <TextField
          label="Last name"
          name="last_name"
          autoComplete="family-name"
          value={values.last_name}
          error={problems.last_name}
          onChange={(event) => change("last_name", event.target.value)}
        />
        <TextField
          label="Email"
          name="email"
          type="email"
          autoComplete="email"
          value={values.email}
          error={problems.email}
          onChange={(event) => change("email", event.target.value)}
        />
        <TextField
          label="Where you are based"
          name="location"
          optional
          autoComplete="address-level2"
          hint="A city is enough."
          value={values.location}
          error={problems.location}
          onChange={(event) => change("location", event.target.value)}
        />
        <ResumeField error={problems.resume} onChange={(file) => change("resume", file)} />
        <TextAreaField
          className="sm:col-span-2"
          label="Cover note (optional)"
          name="cover_note"
          rows={5}
          hint={`Why this job, in your own words. Up to ${COVER_NOTE_MAX.toLocaleString("en-IN")} characters.`}
          value={values.cover_note}
          error={problems.cover_note}
          onChange={(event) => change("cover_note", event.target.value)}
        />
        <ConsentField checked={values.consent} error={problems.consent} onChange={(checked) => change("consent", checked)} />
      </div>
      <Honeypot value={values.website} onChange={(website) => change("website", website)} />
      {alert && <SendAlert alert={alert} />}
      <div>
        <Button type="submit" size="lg" disabled={sending}>
          {sending ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Send aria-hidden />}
          {sending ? "Sending…" : "Send application"}
        </Button>
      </div>
    </form>
  );
}
