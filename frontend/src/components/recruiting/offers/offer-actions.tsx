"use client";

import { useState } from "react";
import dynamic from "next/dynamic";
import { useQueryClient } from "@tanstack/react-query";
import { PencilLine, Send, ThumbsDown, ThumbsUp, Undo2 } from "lucide-react";
import { toast } from "sonner";

import { FailureAlert } from "@/components/performance/failure-alert";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { isStale } from "@/lib/forms/save-failure";
import { describeFailure, isProblemOf, type ProblemMessage } from "@/lib/problem-messages";
import { advanceOffer, offerActions, offersChanged, type OfferView } from "@/lib/recruiting/offers";

/* The dialogs load when first opened. */
const DeclineOfferDialog = dynamic(() => import("./decline-offer-dialog"), { ssr: false });
const WithdrawOfferDialog = dynamic(() => import("./withdraw-offer-dialog"), { ssr: false });

type Step = "send" | "accept" | "decline" | "withdraw";

const CONFIRMATIONS = {
  send: {
    title: (name: string) => `Send the offer to ${name}?`,
    description: "The letter is frozen once it is sent, and the candidate gets it by email. Record their answer here when it comes.",
    confirmLabel: "Send offer",
    pendingLabel: "Sending…",
    done: (name: string) => `Offer sent to ${name}.`,
  },
  accept: {
    title: (name: string) => `Record ${name}'s acceptance?`,
    description: "Record it once the candidate has said yes. They can then be hired from the board.",
    confirmLabel: "Record acceptance",
    pendingLabel: "Recording…",
    done: (name: string) => `Recorded ${name}'s acceptance.`,
  },
} as const;

interface OfferActionsProps {
  offer: OfferView;
  /** Whether the candidate has been hired: an accepted offer can be withdrawn only before that. */
  hired: boolean;
  /** Opens the composer on the draft. */
  onEdit: () => void;
}

/**
 * What HR can do with an offer next, each step confirmed: edit and send a
 * draft, record the candidate's answer to a sent one, or withdraw it.
 */
export function OfferActions({ offer, hired, onEdit }: OfferActionsProps) {
  const queryClient = useQueryClient();
  const actions = offerActions(offer.status, hired);
  const [open, setOpen] = useState<Step | null>(null);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<ProblemMessage | null>(null);

  if (actions.length === 0) {
    return null;
  }

  function start(step: Step) {
    setFailure(null);
    setOpen(step);
  }

  async function advance(step: "send" | "accept") {
    setPending(true);
    setFailure(null);
    try {
      await advanceOffer(offer, step);
      await offersChanged(queryClient, offer.applicationId);
      toast.success(CONFIRMATIONS[step].done(offer.candidateName));
      setOpen(null);
    } catch (error) {
      if (isStale(error) || isProblemOf(error, "offer-state")) {
        // The offer changed underneath: read it again, so what shows (and a retry) uses the latest.
        void offersChanged(queryClient, offer.applicationId);
      }
      setFailure(describeFailure(error));
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="flex flex-wrap gap-2" data-testid="offer-actions">
      {offer.status === "draft" && (
        <Button type="button" variant="secondary" size="sm" onClick={onEdit}>
          <PencilLine aria-hidden />
          Edit draft
        </Button>
      )}
      {actions.includes("send") && (
        <Button type="button" size="sm" onClick={() => start("send")}>
          <Send aria-hidden />
          Send offer
        </Button>
      )}
      {actions.includes("accept") && (
        <Button type="button" size="sm" onClick={() => start("accept")}>
          <ThumbsUp aria-hidden />
          Record acceptance
        </Button>
      )}
      {actions.includes("decline") && (
        <Button type="button" variant="secondary" size="sm" onClick={() => start("decline")}>
          <ThumbsDown aria-hidden />
          Record decline
        </Button>
      )}
      {actions.includes("withdraw") && (
        <Button type="button" variant="secondary" size="sm" onClick={() => start("withdraw")}>
          <Undo2 aria-hidden />
          Withdraw offer
        </Button>
      )}
      {(open === "send" || open === "accept") && (
        <ConfirmDialog
          title={CONFIRMATIONS[open].title(offer.candidateName)}
          description={CONFIRMATIONS[open].description}
          confirmLabel={CONFIRMATIONS[open].confirmLabel}
          pendingLabel={CONFIRMATIONS[open].pendingLabel}
          cancelLabel="Not yet"
          pending={pending}
          onConfirm={() => void advance(open)}
          onCancel={() => setOpen(null)}
          alert={failure && <FailureAlert title={failure.title} detail={failure.detail} />}
        />
      )}
      {open === "decline" && <DeclineOfferDialog offer={offer} onClose={() => setOpen(null)} />}
      {open === "withdraw" && <WithdrawOfferDialog offer={offer} onClose={() => setOpen(null)} />}
    </div>
  );
}
