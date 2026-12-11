"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { LoaderCircle, RotateCw } from "lucide-react";

import { Button } from "@/components/ui/button";

/**
 * Queues a failed job to run again, then reloads the list from the server:
 * a retried job is waiting again, so it leaves the failed list. The code
 * that talks to the API loads on the first click, so the page itself ships
 * only this button.
 */
export function RetryJobButton({ jobId, task }: { jobId: number; task: string }) {
  const router = useRouter();
  const [refreshing, startRefresh] = useTransition();
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const busy = sending || refreshing;

  async function retry() {
    setSending(true);
    setProblem(null);
    let failure: string | null;
    try {
      const { retryJob } = await import("./retry-job");
      failure = await retryJob(jobId);
    } catch {
      // The code itself could not load: the connection is gone.
      failure = "Connection lost. Check your connection and try again.";
    } finally {
      setSending(false);
    }
    if (failure !== null) {
      setProblem(failure);
      return;
    }
    startRefresh(() => router.refresh());
  }

  return (
    <div className="flex flex-col items-end gap-1.5">
      <Button type="button" variant="secondary" size="sm" disabled={busy} aria-label={`Retry job ${jobId}, ${task}`} onClick={() => void retry()}>
        {busy ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <RotateCw aria-hidden />}
        Retry
      </Button>
      {problem && (
        <p role="alert" className="max-w-xs text-right text-sm text-fg">
          {problem}
        </p>
      )}
    </div>
  );
}
