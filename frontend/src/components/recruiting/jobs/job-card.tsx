import Link from "next/link";
import { PanelRightOpen } from "lucide-react";

import { Button } from "@/components/ui/button";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { funnelTotal } from "@/lib/recruiting/funnel";
import type { CompanyDay } from "@/lib/recruiting/pipeline";
import { hasPipeline, hiredText, openForText } from "@/lib/recruiting/requisitions";
import type { JobSummary } from "@/lib/recruiting/types";

import { FunnelSparkline } from "./funnel-sparkline";
import { RequisitionStatusBadge } from "./requisition-status-badge";

interface JobCardProps {
  job: JobSummary;
  /** The company's today, for how long the job has been open. */
  day: CompanyDay;
  /** Opens the job's drawer: its details, where it stands, and what the viewer may do with it. */
  onOpen: (job: JobSummary) => void;
}

/** "Engineering · Bengaluru office". */
function placeText(job: JobSummary): string {
  return `${job.department} · ${job.office}`;
}

function candidatesText(total: number): string {
  if (total === 0) {
    return "No candidates yet";
  }
  return total === 1 ? "1 candidate" : `${total} candidates`;
}

/**
 * A job on the jobs page: its title, where it stands, who is hiring, how many
 * are hired of how many wanted, how long it has been open, and its candidates
 * by stage as a sparkline. Once approved, the title goes to the job's
 * pipeline and Details opens its drawer; a draft or a job waiting for
 * approval has no pipeline yet, so its title opens the drawer.
 */
export function JobCard({ job, day, onOpen }: JobCardProps) {
  const headingId = `job-${job.id}`;
  const pipeline = hasPipeline(job.status);

  return (
    <article aria-labelledby={headingId} className="glaze flex h-full flex-col gap-4 rounded-card p-4 sm:p-5" data-testid="job-card" data-job-id={job.id} data-status={job.status}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1">
          <h2 id={headingId} className="text-lg text-fg">
            {pipeline ? (
              <Link href={`/app/recruiting/jobs/${job.id}`} className="underline-offset-4 hover:underline">
                {job.title}
              </Link>
            ) : (
              <button type="button" aria-haspopup="dialog" onClick={() => onOpen(job)} className="cursor-pointer text-left underline-offset-4 hover:underline">
                {job.title}
              </button>
            )}
          </h2>
          <p className="text-sm text-fg-muted">{placeText(job)}</p>
        </div>
        <RequisitionStatusBadge status={job.status} className="shrink-0" />
      </div>

      <p className="flex items-center gap-2 text-sm text-fg-muted">
        <TileAvatar name={job.hiringManager.name} color={job.hiringManager.tileColor} size="xs" />
        <span>
          <span className="text-fg">{job.hiringManager.name}</span>, hiring manager
        </span>
      </p>

      <p className="flex flex-wrap gap-x-3 gap-y-1 text-sm text-fg-muted">
        <span className="text-fg tabular-nums">{hiredText(job)}</span>
        <span aria-hidden>·</span>
        <span className="tabular-nums">{openForText(job, day)}</span>
      </p>

      <div className="mt-auto flex items-end justify-between gap-3 border-t border-grout pt-4">
        <div className="flex items-end gap-3">
          <FunnelSparkline counts={job.counts} />
          <span className="text-sm text-fg-muted tabular-nums">{candidatesText(funnelTotal(job.counts))}</span>
        </div>
        {pipeline && (
          <Button type="button" variant="ghost" size="sm" aria-haspopup="dialog" onClick={() => onOpen(job)}>
            <PanelRightOpen aria-hidden />
            Details <span className="sr-only">of {job.title}</span>
          </Button>
        )}
      </div>
    </article>
  );
}
