import { Suspense } from "react";
import type { Metadata } from "next";

import { JobList } from "@/components/admin/jobs/job-list";
import { PermissionGate } from "@/components/admin/permission-gate";
import { TableSkeleton } from "@/components/admin/table-skeleton";

export const metadata: Metadata = {
  title: "Background jobs",
};

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/** The background worker's jobs, for admins: failed ones first, with a retry. */
export default function JobsPage({ searchParams }: { searchParams: SearchParams }) {
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Admin</p>
        <h1 className="text-3xl text-fg">Background jobs</h1>
        <p className="max-w-prose text-md text-fg-muted">
          The work the background worker runs: notifications, emails, nightly accruals and reminders. A failed job can be tried again.
        </p>
      </header>
      <Suspense fallback={<TableSkeleton label="Loading the jobs" />}>
        <PermissionGate permission="admin.jobs" refusal="Only admins can manage background jobs.">
          <JobList searchParams={searchParams} />
        </PermissionGate>
      </Suspense>
    </div>
  );
}
