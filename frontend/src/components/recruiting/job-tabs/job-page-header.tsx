import { Suspense } from "react";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { JobName, JobNameSkeleton } from "./job-name";
import { JobTabsFor } from "./job-tabs-for";
import { JobTabsSkeleton, type JobTab } from "./job-tabs";

interface JobPageHeaderProps {
  params: Promise<{ id: string }>;
  current: JobTab;
  title: string;
  description: string;
}

/**
 * The top of a job's AI pages: the way back to every job, the page's name,
 * the job's, what the page is for, and the job's tabs. The job's name and
 * tabs need the address, so they stream in; the rest is part of the
 * prerendered page.
 */
export function JobPageHeader({ params, current, title, description }: JobPageHeaderProps) {
  return (
    <>
      <header className="flex flex-col gap-3">
        <Link href="/app/recruiting" className="inline-flex w-fit items-center gap-1.5 text-sm text-fg-muted hover:text-fg">
          <ArrowLeft aria-hidden className="size-4" />
          All jobs
        </Link>
        <p className="eyebrow enter-rise">Recruiting</p>
        <h1 className="text-3xl text-fg">{title}</h1>
        <Suspense fallback={<JobNameSkeleton />}>
          <JobName params={params} />
        </Suspense>
        <p className="max-w-prose text-md text-fg-muted">{description}</p>
      </header>
      <Suspense fallback={<JobTabsSkeleton />}>
        <JobTabsFor params={params} current={current} />
      </Suspense>
    </>
  );
}
