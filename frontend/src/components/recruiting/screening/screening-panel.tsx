"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ListChecks, LoaderCircle, RotateCw, ScanSearch } from "lucide-react";
import { toast } from "sonner";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { FailureAlert } from "@/components/performance/failure-alert";
import { jobTabHref } from "@/components/recruiting/job-tabs/job-tabs";
import { rubricOptions } from "@/components/recruiting/rubric/rubric-requests";
import { useViewer } from "@/components/session/viewer-provider";
import { Button } from "@/components/ui/button";
import { queryKeys } from "@/lib/api/query-keys";
import { problemStatus } from "@/lib/api/request";
import { describeFailure } from "@/lib/problem-messages";
import { blindChangedText } from "@/lib/recruiting/blind";
import { revisionLabel, type Rubric } from "@/lib/recruiting/rubric";
import { failedApplicationIds, isBatchOpen, screenButtonLabel, type ScreeningBatch, type ScreeningList as ScreeningListData } from "@/lib/recruiting/screening";
import { can } from "@/lib/session/viewer";

import { BatchProgress } from "./batch-progress";
import { BlindSwitch } from "./blind-switch";
import { ScreeningList } from "./screening-list";
import { ScreeningSkeleton } from "./screening-skeleton";
import { batchOptions, screeningsOptions, setBlindScreening, startScreening } from "./screening-requests";

/** The screening page's content, for the job in the address. */
export function ScreeningPanel() {
  const { id } = useParams<{ id: string }>();
  // Both are read again whenever the tab opens, even within the cache's 5 s: the rubric may have
  // been approved by someone else a moment ago, and the start button depends on it.
  const list = useQuery({ ...screeningsOptions(id), refetchOnMount: "always" });
  const rubric = useQuery({ ...rubricOptions(id), refetchOnMount: "always" });

  if (list.isPending || rubric.isPending) {
    return <ScreeningSkeleton />;
  }
  if (list.isError) {
    return <InlineProblem error={list.error} onRetry={() => void list.refetch()} />;
  }
  if (rubric.isError) {
    return <InlineProblem error={rubric.error} onRetry={() => void rubric.refetch()} />;
  }
  return <ScreeningFor jobId={id} list={list.data} approved={rubric.data.approved} />;
}

interface ScreeningForProps {
  jobId: string;
  list: ScreeningListData;
  /** The approved rubric screening uses, or null when there is none yet. */
  approved: Rubric | null;
}

/**
 * The job's screening: which rubric it uses, blind mode, the button that
 * screens every applicant who can be, the batch's progress while it runs,
 * and the ranked list.
 */
function ScreeningFor({ jobId, list, approved }: ScreeningForProps) {
  const queryClient = useQueryClient();
  const canManage = can(useViewer(), "recruiting.manage");
  const [starting, setStarting] = useState(false);
  const [changingBlind, setChangingBlind] = useState(false);
  const [problem, setProblem] = useState<{ title: string; detail: string } | null>(null);
  const listKey = screeningsOptions(jobId).queryKey;

  const openBatchId = isBatchOpen(list.batch) ? (list.batch?.id ?? null) : null;
  const polled = useQuery({ ...batchOptions(openBatchId ?? ""), enabled: openBatchId !== null });
  const batch: ScreeningBatch | null = polled.data && polled.data.id === list.batch?.id ? polled.data : list.batch;

  // Once the polled batch has finished, the list is read again for its ranking.
  const finished = polled.data !== undefined && !isBatchOpen(polled.data) && polled.data.id === list.batch?.id && isBatchOpen(list.batch);
  useEffect(() => {
    if (finished) {
      void queryClient.invalidateQueries({ queryKey: screeningsOptions(jobId).queryKey });
    }
  }, [finished, jobId, queryClient]);

  async function screen(applicationIds: string[] | null) {
    setProblem(null);
    setStarting(true);
    try {
      const started = await startScreening(jobId, applicationIds);
      queryClient.setQueryData(batchOptions(started.id).queryKey, started);
      queryClient.setQueryData(listKey, (current) => (current ? { ...current, batch: started } : current));
    } catch (error) {
      setProblem(describeFailure(error));
      if (problemStatus(error) === 409) {
        // Someone started a batch, or the rubric changed, meanwhile: show what is true now.
        void queryClient.invalidateQueries({ queryKey: queryKeys.recruitingAi.all });
      }
    } finally {
      setStarting(false);
    }
  }

  async function changeBlind(blind: boolean) {
    setProblem(null);
    setChangingBlind(true);
    try {
      await setBlindScreening(jobId, blind);
      // Names become labels (or labels names) in every screening read.
      await queryClient.invalidateQueries({ queryKey: queryKeys.recruitingAi.all });
      toast.success(blindChangedText(blind));
    } catch (error) {
      setProblem(describeFailure(error));
    } finally {
      setChangingBlind(false);
    }
  }

  const running = isBatchOpen(batch);
  const failed = batch?.status === "partial" ? failedApplicationIds(list.items) : [];
  const eligible = list.eligible;

  return (
    <div className="flex flex-col gap-6" data-testid="screening-panel">
      <section aria-labelledby="screening-setup-heading" className="glaze flex flex-col gap-5 rounded-card p-5 sm:p-6">
        <h2 id="screening-setup-heading" className="sr-only">
          Screening setup
        </h2>
        <RubricLine jobId={jobId} approved={approved} />
        <BlindSwitch blind={list.blind} onChange={(blind) => void changeBlind(blind)} disabled={!canManage || changingBlind || running} />
        {canManage && (
          <div className="flex flex-wrap items-center gap-3">
            <Button
              type="button"
              disabled={approved === null || running || starting || eligible === 0}
              onClick={() => void screen(null)}
              data-testid="start-screening"
            >
              {starting ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <ScanSearch aria-hidden />}
              {screenButtonLabel(eligible)}
            </Button>
            {failed.length > 0 && !running && (
              <Button type="button" variant="secondary" disabled={starting} onClick={() => void screen(failed)}>
                <RotateCw aria-hidden />
                Screen the rest ({failed.length})
              </Button>
            )}
            {eligible === 0 && <p className="text-sm text-fg-muted">No applicant has a resume ready to screen yet.</p>}
          </div>
        )}
        {batch && <BatchProgress batch={batch} />}
        {problem && <FailureAlert title={problem.title} detail={problem.detail} />}
      </section>

      <section aria-labelledby="ranking-heading" className="flex flex-col gap-3">
        <div className="flex flex-col gap-1">
          <h2 id="ranking-heading" className="text-xl text-fg">
            Ranked applicants
          </h2>
          <p className="max-w-prose text-sm text-fg-muted">
            Screening ranks and flags; it never moves, rejects or hides anyone. Totals are out of 3 and count only quotes found in the resume.
          </p>
        </div>
        {list.items.length === 0 ? (
          <p className="flex items-center gap-2.5 rounded-tile border border-dashed border-grout-strong px-4 py-6 text-md text-fg-muted">
            <ListChecks aria-hidden className="size-4" />
            {running ? "The ranking appears here when the screening finishes." : "Nobody has been screened yet."}
          </p>
        ) : (
          <ScreeningList items={list.items} />
        )}
      </section>
    </div>
  );
}

/** Which rubric screening uses, with the way to it; without an approved one, screening waits. */
function RubricLine({ jobId, approved }: { jobId: string; approved: Rubric | null }) {
  const href = jobTabHref(jobId, "rubric");
  if (approved === null) {
    return (
      <p className="text-md text-fg" data-testid="screening-rubric">
        Screening needs an approved rubric first.{" "}
        <Link href={href} className="text-terracotta underline-offset-4 hover:underline">
          Go to the rubric
        </Link>
      </p>
    );
  }
  return (
    <p className="text-md text-fg-muted" data-testid="screening-rubric">
      Screening against{" "}
      <Link href={href} className="text-fg underline-offset-4 hover:underline">
        {revisionLabel(approved.revision)} of the rubric
      </Link>
      , approved{approved.decided_by ? ` by ${approved.decided_by.name}` : ""}: {approved.criteria.length} criteria.
    </p>
  );
}
