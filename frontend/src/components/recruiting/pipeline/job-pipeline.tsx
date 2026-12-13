"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useParams, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { UserPlus } from "lucide-react";
import { toast } from "sonner";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { RequisitionStatusBadge } from "@/components/recruiting/jobs/requisition-status-badge";
import { useViewer } from "@/components/session/viewer-provider";
import { Button } from "@/components/ui/button";
import { problemStatus } from "@/lib/api/request";
import { toDisplayProblem } from "@/lib/problem";
import { describeFailure } from "@/lib/problem-messages";
import { useMoveApplication } from "@/lib/recruiting/mutations";
import { companyDay, type CompanyDay } from "@/lib/recruiting/pipeline";
import { pipelineOptions } from "@/lib/recruiting/queries";
import { hiredText, openForText } from "@/lib/recruiting/requisitions";
import type { MoveChoice, PipelineView } from "@/lib/recruiting/types";
import { can } from "@/lib/session/viewer";
import { useApiClock } from "@/lib/time/queries";

import { PipelineBoard } from "./pipeline-board";
import { PipelineSkeleton } from "./pipeline-skeleton";

/* The drawers and the hire dialog load the first time they open. */
const ApplicationDrawer = dynamic(() => import("@/components/recruiting/candidate/application-drawer"), { ssr: false });
const AddCandidateDrawer = dynamic(() => import("./add-candidate-drawer"), { ssr: false });
const HireDialog = dynamic(() => import("./hire-dialog"), { ssr: false });

/** Who is being hired: the application, its version for If-Match, and the name the dialog uses. */
interface Hiring {
  applicationId: string;
  version: number;
  name: string;
}

/** Shows `applicationId` in the address (?application=), or takes it away, without a navigation. */
function showApplicationInAddress(applicationId: string | null) {
  const url = new URL(window.location.href);
  if (applicationId === null) {
    url.searchParams.delete("application");
  } else {
    url.searchParams.set("application", applicationId);
  }
  window.history.replaceState(null, "", `${url.pathname}${url.search}`);
}

/** Why a move did not happen, in a toast; the card is already back where it was. */
function explainMoveFailure(error: unknown, name: string) {
  const status = problemStatus(error);
  if (status === 412 || status === 428) {
    toast.error(`${name} was not moved`, { description: "Someone changed this candidate a moment ago. The board now shows the latest." });
    return;
  }
  // A 409 (the move no longer fits where the application is) says why in the API's own words.
  const detail = status === 409 ? toDisplayProblem(error).detail : undefined;
  toast.error(`${name} was not moved`, { description: detail ?? describeFailure(error).detail });
}

/**
 * The pipeline page: the job, its board, and (named in ?application=) one
 * candidate's drawer. Moves show at once and go back if the API refuses;
 * Hire opens the hire dialog; "Add candidate" opens its drawer.
 */
export function JobPipeline() {
  const { id } = useParams<{ id: string }>();
  const pipeline = useQuery(pipelineOptions(id));
  const clock = useApiClock();

  if (pipeline.isPending || clock.isPending) {
    return <PipelineSkeleton />;
  }
  if (pipeline.isError) {
    return <InlineProblem error={pipeline.error} onRetry={() => void pipeline.refetch()} />;
  }
  if (clock.isError) {
    return <InlineProblem error={clock.error} onRetry={() => void clock.refetch()} />;
  }
  return <JobPipelineFor pipeline={pipeline.data} day={companyDay(clock.data)} />;
}

function JobPipelineFor({ pipeline, day }: { pipeline: PipelineView; day: CompanyDay }) {
  const { job } = pipeline;
  const viewer = useViewer();
  const searchParams = useSearchParams();
  const move = useMoveApplication(job.id);
  // The drawer's application: from the address when the page opens (a link to one candidate), then from the board.
  const [openApplicationId, setOpenApplicationId] = useState(() => searchParams.get("application"));
  const [hiring, setHiring] = useState<Hiring | null>(null);
  const [adding, setAdding] = useState(false);
  const addButton = useRef<HTMLButtonElement>(null);
  // Where focus returns when the drawer closes: the card it was opened from, wherever that card now is.
  const drawerReturn = useRef<HTMLElement | null>(null);
  const canAdd = job.allowedActions.includes("add_application");

  function moveApplication(card: { id: string; version: number; name: string }, choice: MoveChoice) {
    move.mutate({ card, choice }, { onError: (error) => explainMoveFailure(error, card.name) });
  }

  function openDrawer(applicationId: string | null) {
    setOpenApplicationId(applicationId);
    showApplicationInAddress(applicationId);
  }

  function closeDrawer() {
    if (openApplicationId !== null) {
      drawerReturn.current = document.querySelector<HTMLElement>(`[data-application-id="${openApplicationId}"] [data-card-button]`);
    }
    openDrawer(null);
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="glaze flex flex-col gap-4 rounded-card p-4 sm:flex-row sm:items-center sm:justify-between sm:p-5" data-testid="pipeline-job">
        <div className="flex min-w-0 flex-col gap-1">
          <p className="text-xl text-fg">{job.title}</p>
          <p className="text-sm text-fg-muted">
            {job.department} · {job.office} · <span className="text-fg">{job.hiringManager.name}</span>, hiring manager
          </p>
          <p className="text-sm text-fg-muted tabular-nums">
            {hiredText(job)} · {openForText(job, day)}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <RequisitionStatusBadge status={job.status} />
          {canAdd && (
            <Button ref={addButton} type="button" aria-haspopup="dialog" onClick={() => setAdding(true)} data-testid="add-candidate">
              <UserPlus aria-hidden />
              Add candidate
            </Button>
          )}
        </div>
      </div>

      <PipelineBoard
        pipeline={pipeline}
        day={day}
        viewerIsHr={can(viewer, "compensation.write")}
        onMove={moveApplication}
        onHire={(card) => setHiring({ applicationId: card.id, version: card.version, name: card.name })}
        onOpen={(card) => openDrawer(card.id)}
      />

      {openApplicationId !== null && (
        <ApplicationDrawer
          key={openApplicationId}
          applicationId={openApplicationId}
          day={day}
          canSchedule={can(viewer, "recruiting.write")}
          canManageOffers={can(viewer, "compensation.write")}
          canHire={can(viewer, "compensation.write")}
          canEditCandidate={can(viewer, "recruiting.manage")}
          canReplaceResume={can(viewer, "recruiting.manage")}
          onMove={(application, choice) => moveApplication({ id: application.id, version: application.version, name: application.candidate.name }, choice)}
          onHire={(application) => setHiring({ applicationId: application.id, version: application.version, name: application.candidate.name })}
          onClose={closeDrawer}
          returnFocus={drawerReturn}
        />
      )}

      {adding && (
        <AddCandidateDrawer
          job={job}
          onAdded={(application) => {
            setAdding(false);
            toast.success(`${application.candidate.name} is in Applied`);
          }}
          onClose={() => setAdding(false)}
          returnFocus={addButton}
        />
      )}

      {hiring && <HireDialog applicationId={hiring.applicationId} version={hiring.version} name={hiring.name} onClose={() => setHiring(null)} />}
    </div>
  );
}
