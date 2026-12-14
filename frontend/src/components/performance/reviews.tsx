"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useQuery } from "@tanstack/react-query";
import { toast } from "sonner";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { useViewer } from "@/components/session/viewer-provider";
import { SelectField } from "@/components/ui/select-field";
import { Skeleton } from "@/components/ui/skeleton";
import { managesCycles } from "@/lib/performance/access";
import { currentCycle, newestFirst } from "@/lib/performance/cycles";
import { CYCLE_STATUS } from "@/lib/performance/labels";
import { useCycleRequests, useReviewRequests } from "@/lib/performance/mutations";
import { cyclesOptions, reviewsOptions } from "@/lib/performance/queries";
import type { CycleView } from "@/lib/performance/types";
import type { Viewer } from "@/lib/session/viewer";
import { useApiClock } from "@/lib/time/queries";

import { CycleAdmin } from "./cycle-admin";
import { MyReview } from "./my-review";
import { ReviewsSkeleton } from "./performance-skeletons";
import { ReviewsToWrite } from "./reviews-to-write";

/* The cycle dialog loads when HR first opens it. */
const loadCycleDialog = () => import("./cycle-dialog");
const CycleDialog = dynamic(loadCycleDialog, { ssr: false });

/** The reviews page: the viewer's own review, the ones they write, and (for HR) the cycles. */
export function Reviews() {
  const viewer = useViewer();
  const cycles = useQuery(cyclesOptions());
  if (cycles.isPending) {
    return <ReviewsSkeleton />;
  }
  if (cycles.isError) {
    return <InlineProblem error={cycles.error} onRetry={() => void cycles.refetch()} />;
  }
  return <ReviewsFor viewer={viewer} cycles={cycles.data} />;
}

interface DialogState {
  /** The draft cycle being edited, or null for a new one. */
  cycle: CycleView | null;
}

function ReviewsFor({ viewer, cycles }: { viewer: Viewer; cycles: readonly CycleView[] }) {
  const hr = managesCycles(viewer);
  const [chosenId, setChosenId] = useState<string | null>(null);
  const cycle = cycles.find((candidate) => candidate.id === chosenId) ?? currentCycle(cycles);

  return (
    <div className="flex flex-col gap-10">
      {cycle === null ? (
        <p className="rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted">
          {hr ? "There are no review cycles yet. Create the first one below." : "There are no review cycles yet. HR starts one each half year."}
        </p>
      ) : (
        <>
          <SelectField label="Review cycle" value={cycle.id} onChange={(event) => setChosenId(event.target.value)} className="w-full sm:w-56">
            {newestFirst(cycles).map((option) => (
              <option key={option.id} value={option.id}>
                {option.name} ({CYCLE_STATUS[option.status].label.toLowerCase()})
              </option>
            ))}
          </SelectField>
          <CycleReviews key={cycle.id} viewer={viewer} cycle={cycle} />
        </>
      )}
      {hr && <Cycles cycles={cycles} />}
    </div>
  );
}

/** One cycle's reviews for the viewer: their own, then the ones they write. */
function CycleReviews({ viewer, cycle }: { viewer: Viewer; cycle: CycleView }) {
  const requests = useReviewRequests();
  const withRecord = viewer.employee !== null;
  const mine = useQuery({ ...reviewsOptions(cycle.id, "mine"), enabled: withRecord });
  const toWrite = useQuery(reviewsOptions(cycle.id, "to_write"));
  const own = mine.data?.find((review) => review.employee.id === viewer.employee?.id) ?? mine.data?.[0] ?? null;
  // Everyone may write reviews (HR writes those without a reviewer); people who write none see no empty section.
  const showToWrite = viewer.role !== "employee" || (toWrite.data?.length ?? 0) > 0;

  return (
    <div className="flex flex-col gap-10">
      {withRecord &&
        (mine.isPending ? (
          <ReviewsSkeleton />
        ) : mine.isError ? (
          <InlineProblem error={mine.error} onRetry={() => void mine.refetch()} />
        ) : (
          <MyReview cycle={cycle} review={own} onSubmitSelf={(review, submission) => requests.submitSelf(review, submission)} />
        ))}
      {toWrite.isError ? (
        <InlineProblem error={toWrite.error} onRetry={() => void toWrite.refetch()} />
      ) : (
        toWrite.data &&
        showToWrite && (
          <ReviewsToWrite cycle={cycle} reviews={toWrite.data} onSubmitManager={(review, submission) => requests.submitManager(review, submission)} />
        )
      )}
    </div>
  );
}

/**
 * HR's cycle admin, once the API's clock has said what day it is: a new
 * cycle's dates start from the company's today, never the browser's (the two
 * can be days apart, or months on a stack frozen at its anchor date).
 */
function Cycles({ cycles }: { cycles: readonly CycleView[] }) {
  const clock = useApiClock();
  if (clock.isPending) {
    return <CyclesSkeleton />;
  }
  if (clock.isError) {
    return <InlineProblem error={clock.error} onRetry={() => void clock.refetch()} />;
  }
  return <CyclesOn today={clock.data.today} cycles={cycles} />;
}

/** The cycles section as outlines while the clock loads: the heading and its button, then two cycles. */
function CyclesSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-5">
      <span className="sr-only">Loading the review cycles</span>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <Skeleton className="h-14 w-96 max-w-full" />
        <Skeleton className="h-10 w-32" />
      </div>
      <div className="flex flex-col gap-grout">
        {Array.from({ length: 2 }, (_, index) => (
          <Skeleton key={index} className="h-32 rounded-card" />
        ))}
      </div>
    </div>
  );
}

/** The cycle admin, with the dialog for a new or draft cycle. */
function CyclesOn({ today, cycles }: { today: string; cycles: readonly CycleView[] }) {
  const requests = useCycleRequests();
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const trigger = useRef<HTMLElement | null>(null);

  function open(cycle: CycleView | null, from: HTMLElement) {
    trigger.current = from;
    setDialog({ cycle });
  }

  return (
    <>
      <CycleAdmin
        cycles={cycles}
        onNew={(from) => open(null, from)}
        onEdit={(cycle, from) => open(cycle, from)}
        onPreloadDialog={() => void loadCycleDialog()}
        onActivate={(cycle) => requests.activate(cycle).then((started) => toast.success(`${started.name} has started`))}
        onCloseCycle={(cycle) => requests.close(cycle).then((closed) => toast.success(`${closed.name} is closed`))}
      />
      {dialog && (
        <CycleDialog
          cycle={dialog.cycle === null ? null : (cycles.find((candidate) => candidate.id === dialog.cycle?.id) ?? dialog.cycle)}
          cycles={cycles}
          today={today}
          requests={requests}
          onSaved={(name, created) => {
            setDialog(null);
            toast.success(created ? `${name} created as a draft` : `${name} saved`);
          }}
          onStale={() => void requests.refresh()}
          onClose={() => setDialog(null)}
          returnFocus={trigger}
        />
      )}
    </>
  );
}
