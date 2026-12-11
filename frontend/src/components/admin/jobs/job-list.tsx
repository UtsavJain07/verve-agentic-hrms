import Link from "next/link";
import { CircleCheck } from "lucide-react";

import { PageProblem } from "@/components/feedback/page-problem";
import { Badge } from "@/components/ui/badge";
import type { Job } from "@/lib/api/types";
import { JOB_FILTERS, JOB_FILTER_LABELS, JOB_STATUS_LABELS, JOB_STATUS_TONES, jobFilterOf, taskName, type JobFilter } from "@/lib/admin/jobs";
import { formatCompanyTime } from "@/lib/people/timeline";
import { load, pageApi } from "@/lib/server/page-api";
import { cn } from "@/lib/utils";

import { CursorPager } from "../cursor-pager";
import { RetryJobButton } from "./retry-job-button";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

const PAGE_SIZE = 25;

function filterHref(filter: JobFilter): string {
  return filter === "failed" ? "/app/admin/jobs" : `/app/admin/jobs?status=${filter}`;
}

/**
 * The background worker's jobs, newest first, rendered on the server and
 * filtered with links. Failed jobs show first and can be retried.
 */
export async function JobList({ searchParams }: { searchParams: SearchParams }) {
  const [query, api] = await Promise.all([searchParams, pageApi()]);
  const filter = jobFilterOf(query.status);
  const cursor = typeof query.cursor === "string" ? query.cursor : undefined;
  const status = filter === "all" ? undefined : filter;
  const page = await load(api.GET("/admin/jobs", { params: { query: { status, cursor, limit: PAGE_SIZE } } }));

  return (
    <div className="flex flex-col gap-5">
      <nav aria-label="Job status" className="flex flex-wrap gap-2">
        {JOB_FILTERS.map((option) => (
          <Link
            key={option}
            href={filterHref(option)}
            aria-current={option === filter ? "page" : undefined}
            className={cn(
              "inline-flex h-9 items-center rounded-chip border px-3.5 text-sm",
              option === filter ? "border-terracotta/60 bg-terracotta/12 text-fg" : "border-grout-strong text-fg-muted hover:text-fg",
            )}
          >
            {JOB_FILTER_LABELS[option]}
          </Link>
        ))}
      </nav>
      {page.ok ? (
        <section aria-labelledby="jobs-heading" className="flex flex-col gap-4">
          <h2 id="jobs-heading" className="sr-only">
            {JOB_FILTER_LABELS[filter]} jobs
          </h2>
          {page.data.items.length === 0 ? (
            <p className="flex items-center gap-2.5 rounded-tile border border-dashed border-grout-strong px-4 py-6 text-md text-fg-muted">
              <CircleCheck aria-hidden className="size-4 text-jade" />
              {filter === "failed" ? "No failed jobs. Everything the worker tried has gone through." : "No jobs here."}
            </p>
          ) : (
            <ul className="flex flex-col gap-2">
              {page.data.items.map((job) => (
                <JobRow key={job.id} job={job} />
              ))}
            </ul>
          )}
          <CursorPager href={filterHref(filter)} next={page.data.next_cursor} paged={cursor !== undefined} />
        </section>
      ) : (
        <PageProblem problem={page.problem} />
      )}
    </div>
  );
}

function JobRow({ job }: { job: Job }) {
  const when = job.last_event_at ?? job.scheduled_at;
  return (
    <li className="flex flex-wrap items-start justify-between gap-4 rounded-tile border border-grout bg-surface-1 px-4 py-3" data-testid="job">
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="font-mono text-md text-fg">{taskName(job.task)}</span>
          <Badge tone={JOB_STATUS_TONES[job.status]}>{JOB_STATUS_LABELS[job.status]}</Badge>
        </p>
        <p className="text-sm text-fg-muted">
          Job {job.id} on the {job.queue} queue, {job.attempts} {job.attempts === 1 ? "attempt" : "attempts"}
          {when ? `, last ${formatCompanyTime(when)}` : ""}
        </p>
        {Object.keys(job.args).length > 0 && (
          <details className="text-sm">
            <summary className="w-fit cursor-pointer py-0.5 text-fg-muted hover:text-fg">Arguments</summary>
            <pre className="mt-1.5 overflow-x-auto rounded-tile bg-surface-2 px-3 py-2 font-mono text-xs text-fg">{JSON.stringify(job.args, null, 2)}</pre>
          </details>
        )}
      </div>
      {job.status === "failed" && <RetryJobButton jobId={job.id} task={taskName(job.task)} />}
    </li>
  );
}
