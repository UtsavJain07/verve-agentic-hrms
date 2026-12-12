"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useInfiniteQuery, useQueryClient } from "@tanstack/react-query";
import { Banknote, LoaderCircle, Plus } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { queryKeys } from "@/lib/api/query-keys";
import { useStreamEvent } from "@/lib/notifications/stream-bus";
import { runsOptions } from "@/lib/payroll/queries";
import { useApiClock } from "@/lib/time/queries";

import { RunCard } from "./run-card";
import { RunsSkeleton } from "./runs-skeleton";

/* The dialog loads when first wanted; hovering or focusing the button fetches it early. */
const loadNewRunDialog = () => import("./new-run-dialog");
const NewRunDialog = dynamic(loadNewRunDialog, { ssr: false });

const COUNT = new Intl.NumberFormat("en-IN");

/**
 * Every payroll run, newest month first, one card each, and "New run" for
 * this month or the last. A run being computed moves along on its card as
 * the live connection reports progress, without a reload.
 */
export function Runs() {
  const queryClient = useQueryClient();
  const runs = useInfiniteQuery(runsOptions());
  const clock = useApiClock();
  const [creating, setCreating] = useState(false);
  const newRun = useRef<HTMLButtonElement>(null);

  useStreamEvent("payroll.progress", () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.payroll.runs });
  });

  if (runs.isPending) {
    return <RunsSkeleton />;
  }
  if (runs.isError) {
    return <InlineProblem error={runs.error} onRetry={() => void runs.refetch()} />;
  }

  const items = runs.data.pages.flatMap((page) => page.items);
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-md text-fg-muted" data-testid="run-count">
          {items.length === 0 ? "No runs yet." : `${COUNT.format(items.length)}${runs.hasNextPage ? "+" : ""} ${items.length === 1 ? "run" : "runs"}, newest month first.`}
        </p>
        <Button
          ref={newRun}
          type="button"
          onPointerEnter={() => void loadNewRunDialog()}
          onFocus={() => void loadNewRunDialog()}
          onClick={() => setCreating(true)}
        >
          <Plus aria-hidden />
          New run
        </Button>
      </div>

      {items.length === 0 ? (
        <div className="flex flex-col items-center gap-3 rounded-card border border-dashed border-grout-strong px-6 py-14 text-center" data-testid="runs-empty">
          <Banknote aria-hidden className="size-8 text-fg-muted" />
          <h2 className="text-lg text-fg">No payroll runs yet</h2>
          <p className="max-w-prose text-md text-fg-muted">Start with this month: a run works out everyone&apos;s pay, checks it, and goes to a second HR user to finalize.</p>
        </div>
      ) : (
        <ul className="grid gap-grout md:grid-cols-2 xl:grid-cols-3" data-testid="payroll-runs">
          {items.map((run) => (
            <li key={run.id}>
              <RunCard run={run} />
            </li>
          ))}
        </ul>
      )}

      {runs.hasNextPage && (
        <Button type="button" variant="secondary" className="self-start" disabled={runs.isFetchingNextPage} onClick={() => void runs.fetchNextPage()}>
          {runs.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
          Show older runs
        </Button>
      )}

      {creating && <NewRunDialog runs={items} today={clock.data?.today ?? null} onClose={() => setCreating(false)} returnFocus={newRun} />}
    </div>
  );
}
