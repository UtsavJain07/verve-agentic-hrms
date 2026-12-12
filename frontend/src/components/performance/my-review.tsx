"use client";

import { useEffect, useRef } from "react";
import { CalendarClock, Hourglass, Info } from "lucide-react";

import { formatDate } from "@/lib/people/dates";
import type { CycleView, ReviewView } from "@/lib/performance/types";

import { ReviewForm, type ReviewSubmission } from "./review-form";
import { ReviewNote } from "./review-note";
import { ReviewStatusBadge } from "./status-badges";
import { WrittenReview } from "./written-review";

interface MyReviewProps {
  cycle: CycleView;
  /** The viewer's review in `cycle`, or null when they have none. */
  review: ReviewView | null;
  /** Sends the self review; settles once the API has it. */
  onSubmitSelf: (review: ReviewView, submission: ReviewSubmission) => Promise<unknown>;
}

/**
 * The viewer's own review in a cycle: the self review to write while it is
 * due, then what they wrote (read-only) while the manager writes theirs, then
 * both once the review is complete.
 */
export function MyReview({ cycle, review, onSubmitSelf }: MyReviewProps) {
  const heading = useRef<HTMLHeadingElement>(null);
  const status = review?.status ?? null;
  const previous = useRef(status);

  useEffect(() => {
    // After submitting, the form is gone: focus moves to the heading of what replaced it.
    if (previous.current === "self_pending" && status === "manager_pending") {
      heading.current?.focus();
    }
    previous.current = status;
  }, [status]);

  const reviewerName = review?.reviewer?.name ?? null;
  return (
    <section aria-labelledby="my-review-heading" className="flex flex-col gap-5" data-testid="my-review">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="my-review-heading" ref={heading} tabIndex={-1} className="text-xl text-fg">
          My review · {cycle.name}
        </h2>
        {review && <ReviewStatusBadge status={review.status} />}
      </div>

      {review === null ? (
        <ReviewNote icon={Info}>
          {cycle.status === "draft"
            ? `${cycle.name} has not started yet. Your review opens when HR starts the cycle.`
            : `You have no review in ${cycle.name}. Reviews are created for the people working here when a cycle starts.`}
        </ReviewNote>
      ) : review.status === "self_pending" ? (
        review.canSubmitSelf ? (
          <>
            <ReviewNote icon={CalendarClock}>
              Your self review is due {formatDate(cycle.selfDue)}. {reviewerName ?? "HR"} reads it before writing their assessment.
            </ReviewNote>
            <ReviewForm
              ratingLegend="How did this cycle go for you?"
              textLabel="What went well, and what you would do differently"
              textHint="Point to goals and work your reviewer can check."
              submitLabel="Submit self review"
              confirm={{
                title: "Submit your self review?",
                description: `${reviewerName ?? "HR"} is told and writes their assessment next. You cannot change your review after this.`,
                confirmLabel: "Submit",
              }}
              onSubmit={(submission) => onSubmitSelf(review, submission)}
            />
          </>
        ) : (
          <ReviewNote icon={Info}>
            {cycle.status === "closed" ? `${cycle.name} closed before your self review was in.` : "Your self review cannot be submitted right now."}
          </ReviewNote>
        )
      ) : (
        <div className="flex flex-col gap-4">
          {review.status === "manager_pending" && (
            <ReviewNote icon={Hourglass}>
              {reviewerName
                ? `Waiting for ${reviewerName}'s assessment, due ${formatDate(cycle.managerDue)}.`
                : `HR writes your assessment, due ${formatDate(cycle.managerDue)}.`}
            </ReviewNote>
          )}
          {review.manager && <WrittenReview heading={reviewerName ? `${reviewerName}'s assessment` : "HR's assessment"} review={review.manager} />}
          {review.self && <WrittenReview heading="Your self review" review={review.self} />}
        </div>
      )}
    </section>
  );
}
