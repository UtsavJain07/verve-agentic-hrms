"use client";

import { useId, useState, type FormEvent } from "react";
import { CircleCheck, ThumbsDown, ThumbsUp } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { TextAreaField } from "@/components/ui/text-area-field";
import { FEEDBACK_NOTE_MAX, FEEDBACK_REASONS, type AnswerFeedback as Feedback, type FeedbackReason } from "@/lib/knowledge/ask";
import { cn } from "@/lib/utils";

const REASON_LABELS: Record<FeedbackReason, string> = {
  wrong: "It's wrong",
  incomplete: "It's incomplete",
  not_cited: "Its sources don't back it up",
  outdated: "It's out of date",
  other: "Something else",
};

type Step = { kind: "asking" } | { kind: "explaining" } | { kind: "sending"; feedback: Feedback } | { kind: "sent"; helpful: boolean } | { kind: "failed"; feedback: Feedback; error: unknown };

interface AnswerFeedbackProps {
  /** Sends the feedback; throws when it is refused or cannot be sent. */
  onSend: (feedback: Feedback) => Promise<void>;
}

/**
 * "Was this answer helpful?" under a finished answer. Yes is sent at once; No
 * asks what was wrong (and, if the person likes, a note) first. Feedback can
 * be changed afterwards: the latest replaces the earlier one.
 */
export function AnswerFeedback({ onSend }: AnswerFeedbackProps) {
  const [step, setStep] = useState<Step>({ kind: "asking" });
  const [reason, setReason] = useState<FeedbackReason>("wrong");
  const [note, setNote] = useState("");
  const legendId = useId();

  async function send(feedback: Feedback) {
    setStep({ kind: "sending", feedback });
    try {
      await onSend(feedback);
      setStep({ kind: "sent", helpful: feedback.helpful });
    } catch (error) {
      setStep({ kind: "failed", feedback, error });
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send({ helpful: false, reason, note: note.trim() || undefined });
  }

  if (step.kind === "sent") {
    return (
      <div data-testid="ask-feedback" data-state="sent" className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-fg-muted">
        <p role="status" className="flex items-center gap-1.5">
          <CircleCheck aria-hidden className="size-4 text-jade" />
          {step.helpful ? "Thanks for letting us know it helped." : "Thanks. HR uses this to make the policies and answers clearer."}
        </p>
        <Button type="button" variant="link" size="sm" onClick={() => setStep({ kind: "asking" })}>
          Change your feedback
        </Button>
      </div>
    );
  }

  if (step.kind === "failed") {
    return (
      <div data-testid="ask-feedback" data-state="failed">
        <InlineProblem error={step.error} onRetry={() => void send(step.feedback)} />
      </div>
    );
  }

  const sending = step.kind === "sending";
  if (step.kind === "explaining" || (sending && !step.feedback.helpful)) {
    return (
      <form data-testid="ask-feedback" data-state="explaining" onSubmit={submit} className="flex flex-col gap-3 rounded-tile border border-grout bg-surface-1 p-4">
        <fieldset disabled={sending} className="flex min-w-0 flex-col gap-2">
          <legend className="mb-2 text-sm text-fg">What was wrong with the answer?</legend>
          <div className="flex flex-wrap gap-2">
            {FEEDBACK_REASONS.map((value) => (
              <label
                key={value}
                className={cn(
                  "inline-flex h-8 cursor-pointer items-center rounded-chip border border-grout-strong px-3 text-sm text-fg-muted hover:text-fg",
                  "has-checked:border-lapis/60 has-checked:bg-lapis/12 has-checked:text-fg",
                  "has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-(--focus-ring)",
                )}
              >
                <input type="radio" name={`${legendId}-reason`} value={value} checked={reason === value} onChange={() => setReason(value)} className="sr-only" />
                {REASON_LABELS[value]}
              </label>
            ))}
          </div>
        </fieldset>
        <TextAreaField
          label="Anything to add (optional)"
          rows={2}
          maxLength={FEEDBACK_NOTE_MAX}
          disabled={sending}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" size="sm" disabled={sending}>
            {sending ? "Sending…" : "Send feedback"}
          </Button>
          <Button type="button" variant="ghost" size="sm" disabled={sending} onClick={() => setStep({ kind: "asking" })}>
            Cancel
          </Button>
        </div>
      </form>
    );
  }

  return (
    <div data-testid="ask-feedback" data-state="asking" role="group" aria-labelledby={legendId} className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
      <p id={legendId}>Was this answer helpful?</p>
      <Button type="button" variant="ghost" size="sm" disabled={sending} onClick={() => void send({ helpful: true })}>
        <ThumbsUp aria-hidden />
        Yes
      </Button>
      <Button type="button" variant="ghost" size="sm" disabled={sending} onClick={() => setStep({ kind: "explaining" })}>
        <ThumbsDown aria-hidden />
        No
      </Button>
    </div>
  );
}
