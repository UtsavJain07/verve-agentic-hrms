"use client";

import { useId, useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { CircleCheck, ThumbsDown, ThumbsUp } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { TextAreaField } from "@/components/ui/text-area-field";
import { FEEDBACK_COMMENT_MAX, sendRunFeedback, type FeedbackTag, type RunFeedbackIn } from "@/lib/copilot/actions";
import type { FeedbackRating } from "@/lib/copilot/events";
import { cn } from "@/lib/utils";

/** What can be wrong with a turn, as the tags the API keeps with the feedback. */
export const FEEDBACK_TAGS = [
  { value: "wrong", label: "It's wrong" },
  { value: "incomplete", label: "It's incomplete" },
  { value: "not_cited", label: "Its sources don't back it up" },
  { value: "too_slow", label: "It took too long" },
  { value: "unsafe", label: "It's unsafe or out of line" },
  { value: "other", label: "Something else" },
] as const satisfies readonly { value: FeedbackTag; label: string }[];

type Step = "asking" | "explaining" | "sent";

/**
 * "Did Vera help?" under a finished turn. Yes is sent at once; No asks what
 * went wrong (any of a few reasons, and a comment if the person likes)
 * first. The latest feedback replaces the earlier one, so it can be changed.
 */
export function RunFeedbackPrompt({ runId, initial }: { runId: string; initial: FeedbackRating | null }) {
  const [step, setStep] = useState<Step>(initial === null ? "asking" : "sent");
  const [tags, setTags] = useState<FeedbackTag[]>([]);
  const [comment, setComment] = useState("");
  const legendId = useId();
  const send = useMutation({
    mutationFn: (feedback: RunFeedbackIn) => sendRunFeedback(runId, feedback),
    onSuccess: () => setStep("sent"),
  });
  const sending = send.isPending;
  const helpful = (send.variables?.rating ?? initial) === "up";

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    send.mutate({ rating: "down", tags, comment: comment.trim() || null });
  }

  if (step === "sent") {
    return (
      <div data-testid="run-feedback" data-state="sent" className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-fg-muted">
        <p role="status" className="flex items-center gap-1.5">
          <CircleCheck aria-hidden className="size-4 text-jade" />
          {helpful ? "Thanks for letting us know Vera helped." : "Thanks. This helps make Vera better."}
        </p>
        <Button type="button" variant="link" size="sm" onClick={() => setStep("asking")}>
          Change your feedback
        </Button>
      </div>
    );
  }

  if (step === "explaining") {
    return (
      <form data-testid="run-feedback" data-state="explaining" onSubmit={submit} className="flex flex-col gap-3 rounded-tile border border-grout bg-surface-1 p-4">
        <fieldset disabled={sending} className="flex min-w-0 flex-col gap-2">
          <legend className="mb-2 text-sm text-fg">What went wrong?</legend>
          <div className="flex flex-wrap gap-2">
            {FEEDBACK_TAGS.map((tag) => (
              <label
                key={tag.value}
                className={cn(
                  "inline-flex h-8 cursor-pointer items-center rounded-chip border border-grout-strong px-3 text-sm text-fg-muted hover:text-fg",
                  "has-checked:border-lapis/60 has-checked:bg-lapis/12 has-checked:text-fg",
                  "has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-(--focus-ring)",
                )}
              >
                <input
                  type="checkbox"
                  value={tag.value}
                  checked={tags.includes(tag.value)}
                  onChange={(event) => setTags((current) => (event.target.checked ? [...current, tag.value] : current.filter((value) => value !== tag.value)))}
                  className="sr-only"
                />
                {tag.label}
              </label>
            ))}
          </div>
        </fieldset>
        <TextAreaField
          label="Anything to add (optional)"
          rows={2}
          maxLength={FEEDBACK_COMMENT_MAX}
          disabled={sending}
          value={comment}
          onChange={(event) => setComment(event.target.value)}
        />
        {send.isError && <InlineProblem error={send.error} />}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" size="sm" disabled={sending}>
            {sending ? "Sending…" : "Send feedback"}
          </Button>
          <Button type="button" variant="ghost" size="sm" disabled={sending} onClick={() => setStep("asking")}>
            Cancel
          </Button>
        </div>
      </form>
    );
  }

  return (
    <div data-testid="run-feedback" data-state="asking" className="flex flex-col gap-2">
      <div role="group" aria-labelledby={legendId} className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
        <p id={legendId}>Did Vera help?</p>
        <Button type="button" variant="ghost" size="sm" disabled={sending} onClick={() => send.mutate({ rating: "up", tags: [], comment: null })}>
          <ThumbsUp aria-hidden />
          Yes
        </Button>
        <Button type="button" variant="ghost" size="sm" disabled={sending} onClick={() => setStep("explaining")}>
          <ThumbsDown aria-hidden />
          No
        </Button>
      </div>
      {send.isError && <InlineProblem error={send.error} onRetry={() => send.variables && send.mutate(send.variables)} />}
    </div>
  );
}
