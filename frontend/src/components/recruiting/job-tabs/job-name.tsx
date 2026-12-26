import { load, pageApi } from "@/lib/server/page-api";

type Params = Promise<{ id: string }>;

/** Jobs' ids are UUIDs; anything else cannot be one, so the API is not even asked. */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The line the job's name takes, kept while it loads or when it cannot be read, so nothing below moves. */
export function JobNameSkeleton() {
  return <p aria-hidden className="h-7.5" />;
}

/**
 * The name of the job the page's address names, under the page's heading.
 * The address is known only per request, so pages render this inside a
 * Suspense boundary with JobNameSkeleton as its fallback. A job the viewer
 * cannot read leaves the line empty: the page's own content says why.
 */
export async function JobName({ params }: { params: Params }) {
  const { id } = await params;
  if (!UUID.test(id)) {
    return <JobNameSkeleton />;
  }
  const api = await pageApi();
  const job = await load(api.GET("/recruiting/requisitions/{requisition_id}", { params: { path: { requisition_id: id } } }));
  if (!job.ok) {
    return <JobNameSkeleton />;
  }
  return (
    <p className="h-7.5 truncate text-lg text-fg" data-testid="job-name">
      {job.data.title}
    </p>
  );
}
