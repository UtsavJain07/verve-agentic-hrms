"use client";

import { useState, type FormEvent, type ReactNode } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { BadgeCheck, LoaderCircle, X } from "lucide-react";
import { Dialog } from "radix-ui";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { FailureAlert } from "@/components/performance/failure-alert";
import { FactList, type Fact } from "@/components/profile/fact-list";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { TextField } from "@/components/ui/text-field";
import { explainSaveFailure, type SaveAlert } from "@/lib/forms/save-failure";
import { formatDate } from "@/lib/people/dates";
import { EMPLOYMENT_TYPE_LABELS } from "@/lib/people/labels";
import { formatMoney } from "@/lib/people/money";
import { idempotencyKeys } from "@/lib/performance/idempotency";
import { toHireOutcome, useHire, type HireOutcome } from "@/lib/recruiting/mutations";
import { hirePreviewOptions } from "@/lib/recruiting/queries";
import type { HirePreviewView } from "@/lib/recruiting/types";

/** The API's own check for an email address, so the dialog refuses what the API would. */
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const EMAIL_MAX = 254;

interface HireDialogProps {
  applicationId: string;
  /** The application's version, for If-Match: a hire never lands on an application that changed meanwhile. */
  version: number;
  name: string;
  /** Closing is the parent's job: the dialog is mounted only while it is open. */
  onClose: () => void;
}

/** "12 tasks from Engineering onboarding", or that none will start. */
function onboardingText(preview: HirePreviewView): string {
  if (preview.onboardingTasks === 0) {
    return "No onboarding checklist starts.";
  }
  const tasks = preview.onboardingTasks === 1 ? "1 task" : `${preview.onboardingTasks} tasks`;
  return preview.onboardingTemplates.length > 0 ? `${tasks} from ${preview.onboardingTemplates.join(", ")}` : tasks;
}

function previewFacts(preview: HirePreviewView): Fact[] {
  return [
    { term: "Job", detail: preview.title },
    { term: "Department", detail: preview.department },
    { term: "Office", detail: preview.office },
    { term: "Employment", detail: EMPLOYMENT_TYPE_LABELS[preview.employmentType] },
    { term: "Grade", detail: preview.grade },
    { term: "Yearly cost to company", detail: formatMoney(preview.annualCtc, "INR") },
    { term: "Starts", detail: formatDate(preview.startDate) },
    { term: "Manager", detail: preview.manager ?? "No manager yet" },
    { term: "Onboarding", detail: onboardingText(preview) },
  ];
}

/**
 * Hiring from an accepted offer, for HR: what the hire will create (from the
 * offer), the work email to give the new person (theirs to change), then
 * Hire. The person, their sign-in, their onboarding checklist and the
 * application's last move happen together, once: the dialog's idempotency
 * keys make a second press (or a retry) with the same email the same hire.
 */
export default function HireDialog({ applicationId, version, name, onClose }: HireDialogProps) {
  const preview = useQuery(hirePreviewOptions(applicationId));
  const hire = useHire();
  // Made once per opening: the same work email sent again (a retry, a second press) is the same hire.
  const [keys] = useState(idempotencyKeys);
  const [outcome, setOutcome] = useState<HireOutcome | null>(null);

  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open) {
          onClose();
        }
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-bg/70 backdrop-blur-sm data-[state=open]:animate-[fade-in_var(--transition-duration-ui)_ease-out]" />
        <Dialog.Content
          onInteractOutside={(event) => event.preventDefault()}
          className="enter-dialog fixed inset-x-0 top-[6dvh] z-50 mx-auto flex max-h-[88dvh] w-[min(34rem,calc(100vw-1rem))] flex-col overflow-hidden rounded-card border border-grout-strong bg-surface-2 shadow-glaze"
          data-testid="hire-dialog"
        >
          {outcome ? (
            <Hired name={name} outcome={outcome} />
          ) : (
            <>
              <DialogHeader title={`Hire ${name}`} description="Check what the hire creates, then confirm. It cannot be undone from here." />
              {preview.isPending ? (
                <div role="status" className="flex flex-col gap-3 px-6 py-6">
                  <span className="sr-only">Loading what the hire creates</span>
                  <Skeleton className="h-48 rounded-card" />
                  <Skeleton className="h-10" />
                </div>
              ) : preview.isError ? (
                <div className="px-6 py-6">
                  <InlineProblem error={preview.error} onRetry={() => void preview.refetch()} />
                </div>
              ) : (
                <HireForm
                  name={name}
                  preview={preview.data}
                  pending={hire.isPending}
                  onHire={(workEmail, failed) =>
                    hire.mutate(
                      { application: { id: applicationId, version }, workEmail, idempotencyKey: keys.keyFor(`hire ${applicationId}`, { work_email: workEmail }) },
                      { onSuccess: (answer) => setOutcome(toHireOutcome(answer)), onError: failed },
                    )
                  }
                />
              )}
            </>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function DialogHeader({ title, description }: { title: string; description: string }) {
  return (
    <header className="flex items-start gap-4 border-b border-grout px-6 pt-6 pb-5">
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <p className="eyebrow">Hire</p>
        <Dialog.Title className="text-2xl text-fg">{title}</Dialog.Title>
        <Dialog.Description className="text-md text-fg-muted">{description}</Dialog.Description>
      </div>
      <Dialog.Close asChild>
        <Button type="button" variant="ghost" size="icon" aria-label="Close" className="-mt-1 -mr-2">
          <X aria-hidden />
        </Button>
      </Dialog.Close>
    </header>
  );
}

interface HireFormProps {
  name: string;
  preview: HirePreviewView;
  pending: boolean;
  onHire: (workEmail: string, failed: (error: unknown) => void) => void;
}

function HireForm({ name, preview, pending, onHire }: HireFormProps) {
  const [workEmail, setWorkEmail] = useState(preview.workEmail);
  const [emailError, setEmailError] = useState<string | undefined>(undefined);
  const [alert, setAlert] = useState<SaveAlert | null>(null);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const email = workEmail.trim();
    if (!EMAIL.test(email) || email.length > EMAIL_MAX) {
      setEmailError("Enter a full work email address.");
      return;
    }
    setEmailError(undefined);
    setAlert(null);
    onHire(email, (error) => {
      setAlert(
        explainSaveFailure<"work_email">(error, {
          fieldFor: (field) => (field === "work_email" ? "work_email" : null),
          showOnField: (_field, message) => setEmailError(message),
          conflict: { field: "work_email", message: "Someone already has this work email. Choose another." },
        }),
      );
    });
  }

  return (
    <form noValidate onSubmit={submit} className="flex min-h-0 flex-col">
      <div className="flex min-h-0 flex-col gap-6 overflow-y-auto px-6 py-6">
        <FactList facts={previewFacts(preview)} />
        <TextField
          label="Work email"
          type="email"
          autoComplete="off"
          hint="Their sign-in, and where Verve writes to them."
          value={workEmail}
          onChange={(event) => setWorkEmail(event.target.value)}
          error={emailError}
        />
      </div>
      <footer className="flex flex-col gap-3 border-t border-grout px-6 py-4">
        {alert && <FailureAlert title={alert.title} detail={alert.detail} />}
        <div className="flex flex-wrap justify-end gap-3">
          <Dialog.Close asChild>
            <Button type="button" variant="secondary">
              Cancel
            </Button>
          </Dialog.Close>
          <Button type="submit" disabled={pending} data-testid="confirm-hire">
            {pending ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <BadgeCheck aria-hidden />}
            {pending ? "Hiring…" : `Hire ${name}`}
          </Button>
        </div>
      </footer>
    </form>
  );
}

function Hired({ name, outcome }: { name: string; outcome: HireOutcome }) {
  const links: ReactNode[] = [
    <Link key="profile" href={`/app/people/${outcome.employeeId}`} className="text-md text-terracotta underline-offset-4 hover:underline">
      Open {name}&apos;s profile
    </Link>,
  ];
  if (outcome.checklistId) {
    links.push(
      <Link key="checklist" href={`/app/onboarding/${outcome.checklistId}`} className="text-md text-terracotta underline-offset-4 hover:underline">
        Open the onboarding checklist
      </Link>,
    );
  }
  return (
    <>
      <DialogHeader title={`${name} is hired`} description={`Their employee code is ${outcome.employeeCode}. They are in People now.`} />
      <div className="flex flex-col gap-3 px-6 py-6" role="status">
        {links}
      </div>
      <footer className="flex justify-end border-t border-grout px-6 py-4">
        <Dialog.Close asChild>
          <Button type="button">Done</Button>
        </Dialog.Close>
      </footer>
    </>
  );
}
