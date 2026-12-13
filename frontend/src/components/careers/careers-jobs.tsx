import type { Settled } from "@/lib/api/request";
import { openJobsCount } from "@/lib/careers/jobs";
import { loadCareers } from "@/lib/careers/load";
import type { CareersListView } from "@/lib/careers/types";

import { CareersProblem } from "./careers-problem";
import { JobList } from "./job-list";
import { SandboxNotice } from "./sandbox-notice";

/** The open jobs as the list draws them, or why they cannot be shown. */
export function CareersJobsContent({ result }: { result: Settled<CareersListView> }) {
  if (!result.ok) {
    return (
      <CareersProblem
        headingLevel={2}
        title="Open jobs cannot be shown right now"
        detail="The careers page could not reach Verve's API. Try again in a moment."
        retryHref="/careers"
      />
    );
  }
  const { company, sandbox, jobs } = result.data;
  return (
    <div className="flex flex-col gap-8">
      {sandbox && <SandboxNotice />}
      <p className="text-lg text-fg-muted">
        <span className="text-fg">{company}</span> · {openJobsCount(jobs.length)}
      </p>
      <JobList jobs={jobs} />
    </div>
  );
}

/**
 * The open jobs, read on the server for each visit and streamed into the
 * page once the API has answered. Rendered inside the page's Suspense
 * section, so the shell around it is prerendered without them.
 */
export async function CareersJobs() {
  return <CareersJobsContent result={await loadCareers()} />;
}
