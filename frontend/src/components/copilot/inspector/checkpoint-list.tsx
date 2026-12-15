"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation } from "@tanstack/react-query";
import { History, LoaderCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { CopilotCheckpointView } from "@/lib/api/types";
import { formatEventTime } from "@/lib/audit/format";
import { checkpointText } from "@/lib/copilot/inspector";
import { describeFailure } from "@/lib/problem-messages";

import { replayRun } from "./queries";

/**
 * The run's checkpoints: the state kept after each step. Replaying from one
 * runs the rest of the run again as a new run in a thread of its own; its
 * tools answer from this run's records and nothing it proposes can be
 * carried out. The new run opens here once it has started.
 */
export function CheckpointList({ runId, checkpoints }: { runId: string; checkpoints: readonly CopilotCheckpointView[] }) {
  const router = useRouter();
  const [pending, setPending] = useState<string | null>(null);
  const replay = useMutation({
    mutationFn: (checkpointId: string) => replayRun(runId, checkpointId),
    onMutate: (checkpointId) => setPending(checkpointId),
    onSuccess: (run) => router.push(`/app/vera/runs/${run.id}`),
    onSettled: () => setPending(null),
  });

  if (checkpoints.length === 0) {
    return <p className="text-md text-fg-muted">This run kept no checkpoints, so it cannot be replayed from a step.</p>;
  }
  const failure = replay.isError ? describeFailure(replay.error) : null;
  return (
    <div className="flex flex-col gap-3">
      <ol className="flex flex-col divide-y divide-grout rounded-tile border border-grout bg-surface-1" data-testid="checkpoints">
        {checkpoints.map((checkpoint) => {
          const { after, next } = checkpointText(checkpoint);
          const busy = pending === checkpoint.id;
          return (
            <li key={checkpoint.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-3 py-2.5" data-testid="checkpoint" data-step={checkpoint.step}>
              <span className="w-8 shrink-0 text-sm text-fg-muted tabular-nums">{checkpoint.step}</span>
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="text-md text-fg">{after}</span>
                <span className="text-sm text-fg-muted">
                  {next} · <time dateTime={checkpoint.at}>{formatEventTime(checkpoint.at)}</time>
                </span>
              </span>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => replay.mutate(checkpoint.id)}
                disabled={replay.isPending}
                aria-label={`Replay from here: ${after.toLowerCase()}`}
              >
                {busy ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <History aria-hidden />}
                {busy ? "Starting…" : "Replay from here"}
              </Button>
            </li>
          );
        })}
      </ol>
      {failure && (
        <p role="alert" className="text-md text-fg">
          <span className="font-medium">The replay did not start.</span> {failure.title}. {failure.detail}
        </p>
      )}
    </div>
  );
}
