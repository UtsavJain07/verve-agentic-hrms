"use client";

import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { focusField } from "@/components/recruiting/interviews/focus-field";
import { ReasonDialog } from "@/components/recruiting/interviews/reason-dialog";
import { SelectField } from "@/components/ui/select-field";
import { TextAreaField } from "@/components/ui/text-area-field";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";
import { describeFailure, isProblemOf } from "@/lib/problem-messages";
import { DECLINE_REASONS, REASON_MAX, declineOffer, offersChanged, type DeclineReason, type OfferView } from "@/lib/recruiting/offers";

export interface DeclineOfferDialogProps {
  offer: OfferView;
  /** Closing is the parent's job: the dialog is mounted only while it is open. */
  onClose: () => void;
}

/**
 * Recording that the candidate said no, with the reason from the list and
 * what they said. The application stays at Offer, so HR can make another
 * offer or close it. Loaded when first opened.
 */
export default function DeclineOfferDialog({ offer, onClose }: DeclineOfferDialogProps) {
  const queryClient = useQueryClient();
  const [reason, setReason] = useState<DeclineReason | "">("");
  const [note, setNote] = useState("");
  const [checked, setChecked] = useState(false);
  const [pending, setPending] = useState(false);
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const problem = reason === "" ? "Choose the reason the candidate gave." : null;

  async function send(chosen: DeclineReason) {
    setPending(true);
    setAlert(null);
    try {
      await declineOffer(offer, chosen, note);
      await offersChanged(queryClient, offer.applicationId);
      toast.success(`Recorded ${offer.candidateName}'s decline.`);
      onClose();
    } catch (error) {
      if (isStale(error) || isProblemOf(error, "offer-state")) {
        void offersChanged(queryClient, offer.applicationId);
        setAlert(describeFailure(error));
      } else {
        setAlert(explainSaveFailure(error, { fieldFor: () => null, showOnField: () => undefined }));
      }
    } finally {
      setPending(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setChecked(true);
    if (reason === "") {
      focusField(event.currentTarget, "reason");
      return;
    }
    if (!pending) {
      void send(reason);
    }
  }

  return (
    <ReasonDialog
      eyebrow="Offer"
      title={`Record ${offer.candidateName}'s decline?`}
      description="The application stays at Offer: you can then make another offer, or close the application."
      confirmLabel="Record decline"
      pendingLabel="Recording…"
      keepLabel="Not yet"
      pending={pending}
      alert={alert}
      onSubmit={submit}
      onClose={onClose}
    >
      <SelectField
        data-field="reason"
        label="Reason"
        value={reason}
        onChange={(event) => setReason(event.target.value as DeclineReason | "")}
        error={checked && problem !== null ? problem : undefined}
      >
        <option value="">Choose a reason</option>
        {DECLINE_REASONS.map(({ value, label }) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </SelectField>
      <TextAreaField
        label="Note (optional)"
        rows={3}
        maxLength={REASON_MAX}
        value={note}
        onChange={(event) => setNote(event.target.value)}
        hint={`What the candidate said, in a line or two. Up to ${REASON_MAX} characters.`}
      />
    </ReasonDialog>
  );
}
