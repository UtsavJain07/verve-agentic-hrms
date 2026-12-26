import { getViewer } from "@/lib/server/viewer";
import { can } from "@/lib/session/viewer";

import { JobTabs, type JobTab } from "./job-tabs";

type Params = Promise<{ id: string }>;

/**
 * The tabs of the job the page's address names, for the viewer. The address
 * is known only per request, so pages render this inside a Suspense boundary
 * with JobTabsSkeleton as its fallback.
 */
export async function JobTabsFor({ params, current }: { params: Params; current: JobTab }) {
  const [{ id }, viewer] = await Promise.all([params, getViewer()]);
  return <JobTabs jobId={id} current={current} canAudit={viewer !== null && can(viewer, "recruiting.manage")} />;
}
