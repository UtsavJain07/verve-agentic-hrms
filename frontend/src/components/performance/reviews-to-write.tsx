"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown, ClipboardCheck, Hourglass, Info } from "lucide-react";

import { Button } from "@/components/ui/button";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { firstNameOf } from "@/lib/people/names";
import { formatDate } from "@/lib/people/dates";
import type { CycleView, ReviewStatus, ReviewView } from "@/lib/performance/types";
import { cn } from "@/lib/utils";

import { ReviewForm, type ReviewSubmission } from "./review-form";
import { ReviewNote } from "./review-note";
import { ReviewStatusBadge } from "./status-badges";
import { WrittenReview } from "./written-review";

/** Reviews waiting for the viewer come first, then those waiting for the reviewee, then the finished ones. */
const ORDER: Record<ReviewStatus, number> = { manager_pending: 0, self_pending: 1, completed: 2 };

export function byUrgency(reviews: readonly ReviewView[]): ReviewView[] {
  return [...reviews].sort((a, b) => ORDER[a.status] - ORDER[b.status] || a.employee.name.localeCompare(b.employee.name));
}

interface ReviewsToWriteProps {
  cycle: CycleView;
  /** The reviews the viewer writes in `cycle` (their reports', or for HR those without a reviewer). */
  reviews: readonly ReviewView[];
  /** Sends a manager review; settles once the API has it. */
  onSubmitManager: (review: ReviewView, submission: ReviewSubmission) => Promise<unknown>;
}

/** The reviews the viewer writes: who is waiting for them, each with their self review and the form. */
export function ReviewsToWrite({ cycle, reviews, onSubmitManager }: ReviewsToWriteProps) {
  const sorted = byUrgency(reviews);
  const waiting = sorted.filter((review) => review.status === "manager_pending").length;
  return (
    <section aria-labelledby="to-write-heading" className="flex flex-col gap-5" data-testid="reviews-to-write">
      <div className="flex flex-col gap-1">
        <h2 id="to-write-heading" className="text-xl text-fg">
          To write · {cycle.name}
        </h2>
        <p className="text-md text-fg-muted">
          {reviews.length === 0
            ? "You write no reviews in this cycle."
            : waiting === 0
              ? "Nothing waits for you right now."
              : `${waiting} ${waiting === 1 ? "review waits" : "reviews wait"} for your assessment, due ${formatDate(cycle.managerDue)}.`}
        </p>
      </div>
      {sorted.length > 0 && (
        <ul className="flex flex-col gap-grout">
          {sorted.map((review) => (
            <li key={review.id}>
              <ReviewToWrite review={review} cycle={cycle} onSubmitManager={onSubmitManager} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function ReviewToWrite({ review, cycle, onSubmitManager }: { review: ReviewView; cycle: CycleView; onSubmitManager: ReviewsToWriteProps["onSubmitManager"] }) {
  const [open, setOpen] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  const previous = useRef(review.status);
  const panelId = `review-panel-${review.id}`;
  const firstName = firstNameOf(review.employee.name);
  // The API says who may submit the assessment now: the reviewer, or HR standing in, while the cycle is active.
  const writable = review.status === "manager_pending" && review.canSubmitManager;
  const action = open ? "Hide" : writable ? "Write assessment" : "Read";
  const actionLabel = action === "Write assessment" ? `${action} for ${review.employee.name}` : `${action} the review of ${review.employee.name}`;

  useEffect(() => {
    // Once the assessment is in, the form closes and focus goes back to the row's button.
    if (previous.current === "manager_pending" && review.status === "completed") {
      setOpen(false);
      toggle.current?.focus();
    }
    previous.current = review.status;
  }, [review.status]);

  return (
    <article aria-labelledby={`${panelId}-name`} className="glaze flex flex-col rounded-card" data-testid="review-to-write" data-review-id={review.id}>
      <div className="flex flex-wrap items-center gap-3 p-4 sm:p-5">
        <TileAvatar name={review.employee.name} color={review.employee.tileColor} />
        <div className="flex min-w-0 flex-1 flex-col">
          <h3 id={`${panelId}-name`} className="truncate text-lg text-fg">
            {review.employee.name}
          </h3>
          <p className="truncate text-sm text-fg-muted">{[review.employee.title, review.employee.department].filter(Boolean).join(" · ")}</p>
        </div>
        <ReviewStatusBadge status={review.status} />
        {review.status !== "self_pending" && (
          <Button
            ref={toggle}
            type="button"
            variant="secondary"
            size="sm"
            aria-label={actionLabel}
            aria-expanded={open}
            aria-controls={panelId}
            onClick={() => setOpen(!open)}
          >
            {action}
            <ChevronDown aria-hidden className={cn("transition-transform duration-ui motion-reduce:transition-none", open && "rotate-180")} />
          </Button>
        )}
      </div>

      {review.status === "self_pending" && (
        <div className="px-4 pb-4 sm:px-5 sm:pb-5">
          <ReviewNote icon={Hourglass}>
            Waiting for {firstName}&apos;s self review, due {formatDate(cycle.selfDue)}. You write yours after.
          </ReviewNote>
        </div>
      )}

      {open && review.status !== "self_pending" && (
        <div id={panelId} className="flex flex-col gap-5 border-t border-grout p-4 sm:p-5">
          {review.self && <WrittenReview heading={`${firstName}'s self review`} review={review.self} headingLevel={4} />}
          {review.status === "completed" && review.manager && <WrittenReview heading="Your assessment" review={review.manager} headingLevel={4} />}
          {review.status === "manager_pending" &&
            (writable ? (
              <ReviewForm
                ratingLegend={`How did this cycle go for ${firstName}?`}
                textLabel="Your assessment"
                textHint={`${firstName} reads this once you submit.`}
                submitLabel="Submit assessment"
                confirm={{
                  title: `Submit your assessment of ${review.employee.name}?`,
                  description: `${firstName} is told and can read it at once. You cannot change it after this.`,
                  confirmLabel: "Submit",
                }}
                onSubmit={(submission) => onSubmitManager(review, submission)}
              />
            ) : (
              <ReviewNote icon={Info}>
                {cycle.status === "closed"
                  ? `${cycle.name} is closed, so no more assessments can be submitted.`
                  : `Waiting for ${review.reviewer?.name ?? "HR"} to write the assessment.`}
              </ReviewNote>
            ))}
          {review.status === "completed" && (
            <p className="flex items-center gap-2 text-sm text-fg-muted">
              <ClipboardCheck aria-hidden className="size-4" />
              This review is complete.
            </p>
          )}
        </div>
      )}
    </article>
  );
}
