"use client";

import { useState, type FormEvent } from "react";

import { FormDialog } from "@/components/ui/form-dialog";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import type { SaveAlert } from "@/lib/forms/save-failure";
import { describeFailure } from "@/lib/problem-messages";
import type { CloseJobInput } from "@/lib/recruiting/mutations";
import type { JobClosedReason } from "@/lib/recruiting/types";

interface CloseJobDialogProps {
  title: string;
  pending: boolean;
  onClose: () => void;
  /** Closes the job; a refusal (candidates still open, say) is shown in the dialog. */
  onConfirm: (input: CloseJobInput) => Promise<void>;
}

/**
 * Closing a job: why (every opening filled, or the hiring called off) and
 * whether the candidates still in its pipeline are rejected with it. The API
 * refuses to close over open candidates unless they are rejected, and the
 * dialog says so.
 */
export function CloseJobDialog({ title, pending, onClose, onConfirm }: CloseJobDialogProps) {
  const [reason, setReason] = useState<JobClosedReason>("filled");
  const [rejectRemaining, setRejectRemaining] = useState(false);
  const [alert, setAlert] = useState<SaveAlert | null>(null);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAlert(null);
    onConfirm({ reason, rejectRemaining }).catch((error: unknown) => {
      const { title: problemTitle, detail } = describeFailure(error);
      setAlert({ title: problemTitle, detail });
    });
  }

  return (
    <FormDialog
      eyebrow="Job"
      title={`Close ${title}`}
      description="A closed job takes no new candidates. Its pipeline stays, to look back at."
      submitLabel="Close the job"
      pendingLabel="Closing…"
      pending={pending}
      alert={alert}
      onSubmit={submit}
      onClose={onClose}
    >
      <div className="flex flex-col gap-5">
        <SegmentedChoice
          legend="Why it closes"
          choices={[
            { value: "filled", label: "Every opening is filled" },
            { value: "cancelled", label: "The hiring is called off" },
          ]}
          value={reason}
          onChange={setReason}
        />
        <label className="flex cursor-pointer items-start gap-3 text-md text-fg">
          <input type="checkbox" checked={rejectRemaining} onChange={(event) => setRejectRemaining(event.target.checked)} className="mt-1 size-4 accent-terracotta" />
          <span className="flex flex-col gap-0.5">
            Reject the candidates still in the pipeline
            <span className="text-sm text-fg-muted">Each is rejected as &quot;the position is filled&quot;. Without this, a job with open candidates stays open.</span>
          </span>
        </label>
      </div>
    </FormDialog>
  );
}
