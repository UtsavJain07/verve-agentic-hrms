import { ratingLabel } from "@/lib/performance/labels";
import type { WrittenReview as WrittenReviewData } from "@/lib/performance/types";
import { cn } from "@/lib/utils";

const SUBMITTED = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });

/** "12 Dec 2026", in the reader's own time zone. */
export function formatSubmitted(iso: string): string {
  return SUBMITTED.format(new Date(iso));
}

interface WrittenReviewProps {
  /** "Your self review", "Arjun Mehta's assessment". */
  heading: string;
  review: WrittenReviewData;
  headingLevel?: 3 | 4;
  className?: string;
}

/** A submitted review, read-only: the rating in figures and words, the text, and when it was sent. */
export function WrittenReview({ heading, review, headingLevel = 3, className }: WrittenReviewProps) {
  const Heading = headingLevel === 4 ? "h4" : "h3";
  return (
    <section className={cn("flex flex-col gap-3 rounded-tile border border-grout bg-surface-1 p-4", className)} data-testid="written-review">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <Heading className="text-lg text-fg">{heading}</Heading>
        <p className="text-sm text-fg-muted">Submitted {formatSubmitted(review.submittedAt)}</p>
      </div>
      <p className="flex items-baseline gap-2">
        <span className="font-sans text-2xl leading-none font-semibold text-fg tabular-nums">
          {review.rating}
          <span className="text-md font-normal text-fg-muted"> of 5</span>
        </span>
        <span className="text-md text-fg">{ratingLabel(review.rating)}</span>
      </p>
      <p className="text-md break-words whitespace-pre-line text-fg">{review.text}</p>
    </section>
  );
}
