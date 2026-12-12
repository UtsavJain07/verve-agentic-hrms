"use client";

import { useRef, useState, type FormEvent } from "react";
import { Send } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { TextAreaField } from "@/components/ui/text-area-field";
import { REVIEW_TEXT_MAX, REVIEW_TEXT_MIN, reviewProblems } from "@/lib/performance/forms";
import type { Rating } from "@/lib/performance/types";
import { describeFailure, type ProblemMessage } from "@/lib/problem-messages";

import { FailureAlert } from "./failure-alert";
import { RatingTiles } from "./rating-tiles";

export interface ReviewSubmission {
  rating: Rating;
  text: string;
}

interface ReviewFormProps {
  /** The question the rating answers: "How did your half year go?" */
  ratingLegend: string;
  textLabel: string;
  textHint: string;
  submitLabel: string;
  /** The confirmation before sending, which cannot be undone. */
  confirm: { title: string; description: string; confirmLabel: string };
  /** Sends the review; settles once the API has it (rejects when it refused it). */
  onSubmit: (submission: ReviewSubmission) => Promise<unknown>;
}

/**
 * A review to write: a rating as five tiles and the reasons in words. It is
 * sent only after a confirmation, because a submitted review cannot be
 * changed. Nothing is saved before that.
 */
export function ReviewForm({ ratingLegend, textLabel, textHint, submitLabel, confirm, onSubmit }: ReviewFormProps) {
  const [rating, setRating] = useState<Rating | null>(null);
  const [text, setText] = useState("");
  const [checked, setChecked] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<ProblemMessage | null>(null);
  const ratingGroup = useRef<HTMLFieldSetElement>(null);
  const textBox = useRef<HTMLTextAreaElement>(null);

  const problems = reviewProblems(rating, text);
  const length = text.trim().length;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setChecked(true);
    if (problems.rating) {
      ratingGroup.current?.querySelector("input")?.focus();
      return;
    }
    if (problems.text) {
      textBox.current?.focus();
      return;
    }
    setFailure(null);
    setConfirming(true);
  }

  async function send() {
    if (rating === null) {
      return;
    }
    setPending(true);
    try {
      await onSubmit({ rating, text: text.trim() });
      setConfirming(false);
    } catch (error) {
      setFailure(describeFailure(error));
      setConfirming(false);
    } finally {
      setPending(false);
    }
  }

  return (
    <form noValidate onSubmit={handleSubmit} className="flex flex-col gap-5">
      <RatingTiles legend={ratingLegend} value={rating} onChange={setRating} error={checked ? problems.rating : undefined} groupRef={ratingGroup} />
      <TextAreaField
        ref={textBox}
        label={textLabel}
        rows={7}
        maxLength={REVIEW_TEXT_MAX}
        value={text}
        onChange={(event) => setText(event.target.value)}
        hint={`${textHint} ${length.toLocaleString("en-IN")} of ${REVIEW_TEXT_MAX.toLocaleString("en-IN")} characters${length < REVIEW_TEXT_MIN ? `, at least ${REVIEW_TEXT_MIN}` : ""}.`}
        error={checked ? problems.text : undefined}
      />
      {failure && <FailureAlert title={failure.title} detail={failure.detail} />}
      <div className="flex flex-wrap items-center justify-end gap-3">
        <p className="mr-auto text-sm text-fg-muted">Nothing is saved until you submit, and a submitted review cannot be changed.</p>
        <Button type="submit">
          <Send aria-hidden />
          {submitLabel}
        </Button>
      </div>
      {confirming && (
        <ConfirmDialog
          title={confirm.title}
          description={confirm.description}
          confirmLabel={confirm.confirmLabel}
          pendingLabel="Submitting…"
          cancelLabel="Keep editing"
          pending={pending}
          onConfirm={() => void send()}
          onCancel={() => setConfirming(false)}
        />
      )}
    </form>
  );
}
