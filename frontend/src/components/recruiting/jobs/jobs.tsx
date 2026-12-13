"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { useViewer } from "@/components/session/viewer-provider";
import { Button } from "@/components/ui/button";
import { departmentsOptions } from "@/lib/people/queries";
import { companyDay } from "@/lib/recruiting/pipeline";
import { requisitionsOptions } from "@/lib/recruiting/queries";
import type { JobSummary } from "@/lib/recruiting/types";
import { can } from "@/lib/session/viewer";
import { useApiClock } from "@/lib/time/queries";

import { JobCard } from "./job-card";
import { JobFilters, NO_JOB_FILTERS, type JobFilterValues } from "./job-filters";
import { JobsSkeleton } from "./jobs-skeleton";

/* The drawer (the form, the Markdown preview, the stepper) loads the first time it opens. */
const RequisitionDrawer = dynamic(() => import("./requisition-drawer"), { ssr: false });

/** Which job's drawer is open: an existing job, or a new one (null). */
interface OpenJob {
  id: string | null;
}

/**
 * The jobs page: the filters, "New job" for those who may open one, and a
 * card per job. A card's title goes to the job's pipeline (or, before it has
 * one, opens its drawer); Details opens the drawer.
 */
export function Jobs() {
  const viewer = useViewer();
  // HR and admins see every job, so they can narrow the list to a department; a manager's list is their own jobs.
  const seesAll = can(viewer, "recruiting.manage");
  const [filters, setFilters] = useState<JobFilterValues>(NO_JOB_FILTERS);
  const jobs = useQuery(requisitionsOptions({ status: filters.status || undefined, department_id: filters.departmentId || undefined }));
  const departments = useQuery({ ...departmentsOptions(), enabled: seesAll });
  const clock = useApiClock();
  const [open, setOpen] = useState<OpenJob | null>(null);
  // Where focus returns when the drawer closes: whatever opened it.
  const opener = useRef<HTMLElement | null>(null);
  const filtered = filters.status !== "" || filters.departmentId !== "";

  function openJob(id: string | null) {
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setOpen({ id });
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <JobFilters value={filters} onChange={setFilters} departments={seesAll ? (departments.data?.map((department) => ({ id: department.id, name: department.name })) ?? []) : undefined} />
        {can(viewer, "recruiting.write") && (
          <Button type="button" aria-haspopup="dialog" onClick={() => openJob(null)} data-testid="new-job">
            <Plus aria-hidden />
            New job
          </Button>
        )}
      </div>

      {jobs.isPending || clock.isPending ? (
        <JobsSkeleton />
      ) : jobs.isError ? (
        <InlineProblem error={jobs.error} onRetry={() => void jobs.refetch()} />
      ) : clock.isError ? (
        <InlineProblem error={clock.error} onRetry={() => void clock.refetch()} />
      ) : jobs.data.length === 0 ? (
        <p className="rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted">
          {filtered ? "No jobs match these filters." : "No jobs yet. A new job starts as a draft, and opens once it is approved."}
        </p>
      ) : (
        <ul
          aria-label="Jobs"
          className={jobs.isPlaceholderData ? "grid gap-4 opacity-60 transition-opacity duration-ui sm:grid-cols-2 xl:grid-cols-3" : "grid gap-4 sm:grid-cols-2 xl:grid-cols-3"}
          aria-busy={jobs.isPlaceholderData}
          data-testid="jobs"
        >
          {jobs.data.map((job: JobSummary) => (
            <li key={job.id}>
              <JobCard job={job} day={companyDay(clock.data)} onOpen={(chosen) => openJob(chosen.id)} />
            </li>
          ))}
        </ul>
      )}

      {open && <RequisitionDrawer jobId={open.id} onClose={() => setOpen(null)} returnFocus={opener} />}
    </div>
  );
}
