"use client";

import { useMutation } from "@tanstack/react-query";
import { LoaderCircle, RotateCw, Unplug } from "lucide-react";

import { Button } from "@/components/ui/button";
import { resumeRun } from "@/lib/copilot/actions";
import { describeFailure } from "@/lib/problem-messages";

interface InterruptedCardProps {
  runId: string;
  /** The run is queued again: its stream should carry on. */
  onResumed: () => void;
}

/**
 * Said when the run stopped partway because Verve's server restarted. It
 * resumes from its last finished step, so nothing done already is done
 * twice, and a change already approved is never made again.
 */
export function InterruptedCard({ runId, onResumed }: InterruptedCardProps) {
  const resume = useMutation({ mutationFn: () => resumeRun(runId), onSuccess: onResumed });
  const failure = resume.isError ? describeFailure(resume.error) : null;
  return (
    <section aria-label="Answer interrupted" data-testid="interrupted-card" className="flex flex-col gap-3 rounded-tile border border-grout-strong bg-surface-2 p-4">
      <p className="flex items-start gap-2 text-md text-fg">
        <Unplug aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-muted" />
        Vera was interrupted before finishing. Resume to carry on from the last finished step; nothing done already is done again.
      </p>
      {failure && (
        <p role="alert" className="text-sm text-fg">
          <span className="font-medium">{failure.title}.</span> {failure.detail}
        </p>
      )}
      <Button type="button" variant="secondary" size="sm" className="self-start" disabled={resume.isPending || resume.isSuccess} onClick={() => resume.mutate()}>
        {resume.isPending ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <RotateCw aria-hidden />}
        Resume
      </Button>
    </section>
  );
}
