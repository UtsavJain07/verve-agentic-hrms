"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { LoaderCircle, PinOff } from "lucide-react";

import { Button } from "@/components/ui/button";

/**
 * Unpins the chart on show, then goes back to Analytics without it: the
 * chart leaves the Command Center too. The code that talks to the API loads
 * on the first click, so the page itself ships only this button.
 */
export function UnpinButton({ pinId }: { pinId: string }) {
  const router = useRouter();
  const [leaving, startLeaving] = useTransition();
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const busy = sending || leaving;

  async function unpin() {
    setSending(true);
    setProblem(null);
    let failure: string | null;
    try {
      const { unpinChart } = await import("./unpin");
      failure = await unpinChart(pinId);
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
    startLeaving(() => router.replace("/app/analytics", { scroll: false }));
  }

  return (
    <div className="flex flex-col items-end gap-1.5">
      <Button type="button" variant="secondary" size="sm" disabled={busy} data-testid="unpin-chart" onClick={() => void unpin()}>
        {busy ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <PinOff aria-hidden />}
        Unpin from Command Center
      </Button>
      {problem && (
        <p role="alert" className="max-w-xs text-right text-sm text-fg">
          {problem}
        </p>
      )}
    </div>
  );
}
