"use client";

import { useState, type FormEvent, type RefObject } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { TextAreaField } from "@/components/ui/text-area-field";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";
import { describeFailure, isProblemOf } from "@/lib/problem-messages";
import { CANCEL_REASON_MAX, cancelInterview, interviewOptions, interviewsChanged, kindLabel, type InterviewView } from "@/lib/recruiting/interviews";

import { focusField } from "./focus-field";
import { ReasonDialog } from "./reason-dialog";

export interface CancelInterviewDialogProps {
  interview: InterviewView;
  /** Closing is the parent's job: the dialog is mounted only while it is open. */
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * Cancelling a scheduled interview, with the reason the panel and the
 * candidate are told. The seats stay, as history. Loaded when first opened.
 */
export default function CancelInterviewDialog({ interview, onClose, returnFocus }: CancelInterviewDialogProps) {
  const queryClient = useQueryClient();
  const [reason, setReason] = useState("");
  const [checked, setChecked] = useState(false);
  const [pending, setPending] = useState(false);
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  // A stale version is read again, so trying once more goes through.
  const [version, setVersion] = useState(interview.version);
  const problem = reason.trim() === "" ? "Give the reason: the panel and the candidate read it." : null;

  async function send() {
    setPending(true);
    setAlert(null);
    setRefusal(null);
    try {
      await cancelInterview({ id: interview.id, version }, reason.trim());
      await interviewsChanged(queryClient, interview.applicationId);
      toast.success(`Cancelled the interview with ${interview.candidateName}. The panel and the candidate have been told.`);
      onClose();
    } catch (error) {
      if (isStale(error)) {
        const fresh = await queryClient.fetchQuery(interviewOptions(interview.id)).catch(() => null);
        if (fresh) {
          setVersion(fresh.version);
        }
      }
      if (isProblemOf(error, "interview-state")) {
        void interviewsChanged(queryClient, interview.applicationId);
        setAlert(describeFailure(error));
      } else {
        setAlert(
          explainSaveFailure(error, {
            fieldFor: (field) => (field === "reason" ? "reason" : null),
            showOnField: (_field, message) => setRefusal(message),
          }),
        );
      }
    } finally {
      setPending(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setChecked(true);
    if (problem !== null) {
      focusField(event.currentTarget, "reason");
      return;
    }
    if (!pending) {
      void send();
    }
  }

  return (
    <ReasonDialog
      eyebrow="Interview"
      title={`Cancel the ${kindLabel(interview.kind).toLowerCase()} with ${interview.candidateName}?`}
      description="Everyone on the panel and the candidate are told, with your reason. The interview stays in the history; schedule a new one if it should still happen."
      confirmLabel="Cancel interview"
      pendingLabel="Cancelling…"
      keepLabel="Keep the interview"
      pending={pending}
      alert={alert}
      onSubmit={submit}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <TextAreaField
        data-field="reason"
        label="Reason"
        rows={3}
        maxLength={CANCEL_REASON_MAX}
        value={reason}
        onChange={(event) => setReason(event.target.value)}
        hint={`Up to ${CANCEL_REASON_MAX} characters.`}
        error={(checked ? problem : null) ?? refusal ?? undefined}
      />
    </ReasonDialog>
  );
}
