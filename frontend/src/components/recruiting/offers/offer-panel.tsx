"use client";

import { useState } from "react";
import dynamic from "next/dynamic";
import { useQuery } from "@tanstack/react-query";
import { FilePlus2 } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { ApplicationStage } from "@/lib/api/types";
import { applicationOffersOptions, splitOffers, type OfferView } from "@/lib/recruiting/offers";
import { applicationOptions } from "@/lib/recruiting/queries";

import { LetterPreview } from "./letter-preview";
import { OfferActions } from "./offer-actions";
import { OfferStatusBadges, OfferTerms, PastOffers, offerStatusLine } from "./offer-summary";

/* The composer loads when first opened. */
const OfferComposer = dynamic(() => import("./offer-composer"), {
  ssr: false,
  loading: () => <Skeleton className="h-[28rem]" />,
});

interface OfferPanelProps {
  /** The application whose offer is shown. */
  applicationId: string;
  /** Whether the viewer may write, send and withdraw offers and record the answers: HR only. */
  canManage: boolean;
}

/** The candidate drawer's Offer tab: the offer made to one application, from draft to the answer. */
export function OfferPanel({ applicationId, canManage }: OfferPanelProps) {
  const headingId = `offer-${applicationId}`;
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-4 rounded-card border border-grout p-5" data-testid="offer-panel">
      <h3 id={headingId} className="text-lg text-fg">
        Offer
      </h3>
      {canManage ? <OfferWork applicationId={applicationId} /> : <p className="text-md text-fg-muted">Offers, and the pay in them, are handled by HR.</p>}
    </section>
  );
}

/** In the composer: a new offer, or a draft being changed. */
type Composing = { offer: OfferView | null } | null;

function OfferWork({ applicationId }: { applicationId: string }) {
  const offers = useQuery(applicationOffersOptions(applicationId));
  const application = useQuery(applicationOptions(applicationId));
  const [composing, setComposing] = useState<Composing>(null);

  if (offers.isError) {
    return <InlineProblem error={offers.error} onRetry={() => void offers.refetch()} />;
  }
  if (application.isError) {
    return <InlineProblem error={application.error} onRetry={() => void application.refetch()} />;
  }
  if (offers.isPending || application.isPending) {
    return <Skeleton className="h-48" />;
  }

  const { live, past } = splitOffers(offers.data);
  const { candidate, stage, jobId } = application.data;

  if (composing) {
    return (
      <OfferComposer
        applicationId={applicationId}
        requisitionId={jobId}
        candidateName={candidate.name}
        offer={composing.offer}
        onDone={() => setComposing(null)}
      />
    );
  }
  return (
    <div className="flex flex-col gap-6">
      {live ? (
        <LiveOffer offer={live} hired={stage === "hired"} onEdit={() => setComposing({ offer: live })} />
      ) : (
        <NoLiveOffer stage={stage} afterEarlier={past.length > 0} onMake={() => setComposing({ offer: null })} />
      )}
      {past.length > 0 && <PastOffers offers={past} />}
    </div>
  );
}

function LiveOffer({ offer, hired, onEdit }: { offer: OfferView; hired: boolean; onEdit: () => void }) {
  return (
    <div className="flex flex-col gap-4" data-testid="live-offer">
      <div className="flex flex-col gap-1.5">
        <OfferStatusBadges offer={offer} />
        <p className="text-sm text-fg-muted">{offerStatusLine(offer)}</p>
      </div>
      <OfferTerms offer={offer} />
      <OfferActions offer={offer} hired={hired} onEdit={onEdit} />
      <LetterPreview letter={offer.letter} sent={offer.status !== "draft"} />
    </div>
  );
}

/** No offer in progress: one can be written at the Offer stage, after an earlier one ended or not. */
function NoLiveOffer({ stage, afterEarlier, onMake }: { stage: ApplicationStage; afterEarlier: boolean; onMake: () => void }) {
  if (stage !== "offer") {
    return <p className="text-md text-fg-muted">An offer is written once the application reaches the Offer stage.</p>;
  }
  return (
    <div className="flex flex-col items-start gap-3">
      <p className="text-md text-fg-muted">
        {afterEarlier ? "The last offer ended. Make another, or close the application." : "No offer yet. It starts as a draft that only HR sees."}
      </p>
      <Button type="button" onClick={onMake}>
        <FilePlus2 aria-hidden />
        {afterEarlier ? "Make another offer" : "Make an offer"}
      </Button>
    </div>
  );
}
