"use client";

import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { focusField } from "@/components/recruiting/interviews/focus-field";
import { ReasonDialog } from "@/components/recruiting/interviews/reason-dialog";
import { TextAreaField } from "@/components/ui/text-area-field";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";
import { describeFailure, isProblemOf } from "@/lib/problem-messages";
import { REASON_MAX, offersChanged, withdrawOffer, type OfferStatus, type OfferView } from "@/lib/recruiting/offers";

/** What withdrawing does, by where the offer stands. */
const CONSEQUENCES: Partial<Record<OfferStatus, string>> = {
  draft: "The draft is set aside and never sent.",
  sent: "The offer no longer stands. Verve does not email the candidate about it, so let them know yourself.",
  accepted: "The acceptance is set aside, and the candidate cannot be hired from this offer.",
};

export interface WithdrawOfferDialogProps {
  offer: OfferView;
  /** Closing is the parent's job: the dialog is mounted only while it is open. */
  onClose: () => void;
}

/**
 * Withdrawing an offer (a draft, a sent one, or an accepted one before the
 * hire), with the reason kept on it. Another offer can follow. Loaded when
 * first opened.
 */
export default function WithdrawOfferDialog({ offer, onClose }: WithdrawOfferDialogProps) {
  const queryClient = useQueryClient();
  const [reason, setReason] = useState("");
  const [checked, setChecked] = useState(false);
  const [pending, setPending] = useState(false);
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const problem = reason.trim() === "" ? "Give the reason, for the record." : null;

  async function send() {
    setPending(true);
    setAlert(null);
    setRefusal(null);
    try {
      await withdrawOffer(offer, reason);
      await offersChanged(queryClient, offer.applicationId);
      toast.success(`Withdrew the offer to ${offer.candidateName}.`);
      onClose();
    } catch (error) {
      if (isStale(error) || isProblemOf(error, "offer-state")) {
        void offersChanged(queryClient, offer.applicationId);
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
      eyebrow="Offer"
      title={`Withdraw the offer to ${offer.candidateName}?`}
      description={`${CONSEQUENCES[offer.status] ?? ""} Another offer can follow.`.trim()}
      confirmLabel="Withdraw offer"
      pendingLabel="Withdrawing…"
      keepLabel="Keep the offer"
      pending={pending}
      alert={alert}
      onSubmit={submit}
      onClose={onClose}
    >
      <TextAreaField
        data-field="reason"
        label="Reason"
        rows={3}
        maxLength={REASON_MAX}
        value={reason}
        onChange={(event) => setReason(event.target.value)}
        hint={`Kept with the offer. Up to ${REASON_MAX} characters.`}
        error={(checked ? problem : null) ?? refusal ?? undefined}
      />
    </ReasonDialog>
  );
}
