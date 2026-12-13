import { useId } from "react";

import { Badge } from "@/components/ui/badge";
import { EMPLOYMENT_TYPE_LABELS } from "@/lib/people/labels";
import { companyDateOf } from "@/lib/recruiting/interviews";
import { OFFER_STATUS, annualCtcText, ctcInWords, declineReasonLabel, type OfferView } from "@/lib/recruiting/offers";
import { formatDayLong, formatDayShort } from "@/lib/time/calendar";

/** "Thu 10 Dec", the company's date of an instant the API sent. */
function dayOf(instant: string | null): string {
  return instant ? formatDayShort(companyDateOf(instant)) : "a day not recorded";
}

/** Where an offer stands, in a sentence: who did what, and when. */
export function offerStatusLine(offer: OfferView): string {
  switch (offer.status) {
    case "draft":
      return `Drafted by ${offer.createdBy}. Nothing has gone to the candidate yet.`;
    case "sent":
      return `Sent by ${offer.sentBy ?? "HR"} on ${dayOf(offer.sentAt)}. The answer is due by ${formatDayShort(offer.expiresOn)}.`;
    case "accepted":
      return `Accepted on ${dayOf(offer.decidedAt)}, recorded by ${offer.decidedBy ?? "HR"}.`;
    case "declined":
      return `Declined on ${dayOf(offer.decidedAt)}: ${offer.declineReason ? declineReasonLabel(offer.declineReason).toLowerCase() : "no reason recorded"}.`;
    case "withdrawn":
      return offer.withdrawReason ? `Withdrawn: “${offer.withdrawReason}”` : "Withdrawn.";
  }
}

/** The offer's status as a badge, with a second one once a sent offer is past its answer date. */
export function OfferStatusBadges({ offer }: { offer: OfferView }) {
  const status = OFFER_STATUS[offer.status];
  return (
    <span className="flex flex-wrap items-center gap-2">
      <Badge tone={status.tone}>{status.label}</Badge>
      {offer.expired && <Badge tone="warning">Past its answer date</Badge>}
    </span>
  );
}

/** The terms of an offer as the candidate gets them: the role, who they report to, the pay and the dates. */
export function OfferTerms({ offer }: { offer: OfferView }) {
  const rows: [string, string][] = [
    ["Job title", offer.title],
    ["Grade", offer.grade],
    ["Department", offer.department],
    ["Office", offer.location],
    ["Employment", EMPLOYMENT_TYPE_LABELS[offer.employmentType]],
    ["Reports to", offer.manager?.name ?? "Nobody yet"],
    ["Annual CTC", ctcInWords(offer.annualCtc) ?? annualCtcText(offer.annualCtc)],
    ["Start date", formatDayLong(offer.startDate)],
    ["Answer by", formatDayLong(offer.expiresOn)],
  ];
  return (
    <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2" data-testid="offer-terms">
      {rows.map(([term, value]) => (
        <div key={term} className="flex min-w-0 flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">{term}</dt>
          <dd className="text-md break-words text-fg">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Offers that ended (declined or withdrawn), newest first, with why. */
export function PastOffers({ offers }: { offers: readonly OfferView[] }) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-2">
      <h4 id={headingId} className="text-base font-medium text-fg">
        Earlier offers
      </h4>
      <ul className="flex flex-col gap-2">
        {offers.map((offer) => (
          <li key={offer.id} className="flex flex-col gap-1 rounded-tile border border-grout bg-surface-1 px-4 py-3" data-testid="past-offer">
            <div className="flex flex-wrap items-center gap-2">
              <OfferStatusBadges offer={{ ...offer, expired: false }} />
              <span className="text-md text-fg">
                {offer.title}, {offer.grade}, {annualCtcText(offer.annualCtc)}
              </span>
            </div>
            <p className="text-sm text-fg-muted">{offerStatusLine(offer)}</p>
            {offer.declineNote && <p className="text-sm break-words text-fg-muted">“{offer.declineNote}”</p>}
          </li>
        ))}
      </ul>
    </section>
  );
}
