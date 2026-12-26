import { Suspense } from "react";
import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { JobTabsSkeleton } from "@/components/recruiting/job-tabs/job-tabs";
import { JobTabsFor } from "@/components/recruiting/job-tabs/job-tabs-for";
import { PipelineLoader } from "@/components/recruiting/pipeline/pipeline-loader";

export const metadata: Metadata = {
  title: "Pipeline",
};

type Params = Promise<{ id: string }>;

/**
 * One job's candidates, stage by stage. The heading is part of the
 * prerendered page, and the job's tabs stream in with the address; the board
 * (and the candidate named in ?application=) loads in the browser once the
 * page has, and checks the viewer's role there.
 */
export default function PipelinePage({ params }: { params: Params }) {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <Link href="/app/recruiting" className="inline-flex w-fit items-center gap-1.5 text-sm text-fg-muted hover:text-fg">
          <ArrowLeft aria-hidden className="size-4" />
          All jobs
        </Link>
        <p className="eyebrow enter-rise">Recruiting</p>
        <h1 className="text-3xl text-fg">Pipeline</h1>
      </header>
      <Suspense fallback={<JobTabsSkeleton />}>
        <JobTabsFor params={params} current="pipeline" />
      </Suspense>
      <PipelineLoader />
    </div>
  );
}
